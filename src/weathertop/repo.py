"""Where the API reads rates from.

`RateRepository` is the only way the API and the pricing engine read rates. `InMemoryRepository` runs the
primary collectors (the providers' own sources) and the secondary sources on a timer, keeps each one's last
good result, and rebuilds the served catalog (merge.py) when anything changed.

Every distinct result is a *snapshot*, folded into each source's history (history.Timeline), and the change
feed is made by comparing consecutive snapshots. With a store (`WEATHERTOP_DATABASE_URL`, store.py) the
documents, snapshots and changes are also written to the database, and at startup the history is rebuilt from
it before the first collection, so it survives restarts. Serving never waits on the database:
- unreachable at startup: serve from the live sources, and keep trying to open it on every refresh;
- a write fails: keep it (pending) and write it, in order, on the next refresh; then rebuild from the store.
Without a store the same history is kept in memory, from the process's start.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import logging
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

import httpx

from . import crosscheck, genai_prices, merge, serialize
from .catalog import Catalog, Model, Provider
from .collector import CollectError, Collector, CollectResult
from .history import Change, Timeline
from .settings import Settings
from .sources import DocumentCache, Fetched, SourceStatus, digest, fetch, http_client, mark_loaded
from .store import Document, Store, redact

log = logging.getLogger(__name__)

# Modules holding primary collectors: every class in them with string `id` and `provider_id` attributes and a
# `collect` method is one (instantiated without arguments).
PRIMARY_MODULES = [
    "primary_anthropic",
    "primary_openai",
    "primary_google",
    "primary_gemini_api",
    "primary_vertex",
    "primary_copilot",
    "primary_devin",
    "primary_xai",
    "primary_typesafe",
    "primary_tavily",
]


def discover_collectors() -> list[Collector]:
    found: dict[str, Collector] = {}
    for name in PRIMARY_MODULES:
        try:
            module = importlib.import_module(f"{__package__}.{name}")
        except ModuleNotFoundError as exc:
            if exc.name != f"{__package__}.{name}":
                raise
            continue
        for obj in vars(module).values():
            if (isinstance(obj, type) and isinstance(getattr(obj, "id", None), str)
                    and isinstance(getattr(obj, "provider_id", None), str) and hasattr(obj, "collect")
                    and obj.__module__ == module.__name__):
                found.setdefault(obj.id, obj())
    return list(found.values())


class RateRepository(Protocol):
    def ready(self) -> bool: ...
    def providers(self) -> list[Provider]: ...
    def provider(self, provider_id: str) -> Provider | None: ...
    def find_model(self, provider_id: str, ref: str) -> Model | None: ...
    def provider_state(self, provider_id: str) -> merge.ProviderState: ...
    def external_prices(self) -> list[crosscheck.ExternalPrice]: ...
    def sources(self) -> list[SourceStatus]: ...
    def changes(self) -> list[Change]: ...  # oldest first
    def store_status(self) -> StoreStatus: ...


@dataclass
class StoreStatus:
    """For GET /v1/sources."""

    backend: str  # "postgresql", "sqlite", or "memory" (no store: history since the process started)
    url: str | None = None  # without its password
    open: bool = False
    schema_version: int | None = None
    restored_at: datetime | None = None  # when the history was last rebuilt from it
    snapshots: int = 0  # distinct results, all sources
    changes: int = 0
    pending_writes: int = 0  # waiting for the database (retried every retry_seconds)
    last_write_at: datetime | None = None
    last_error: str | None = None


@dataclass
class _Write:
    """One write to the store: a source's new documents, and a snapshot, or a touch of the latest one."""

    kind: str  # "snapshot", "touch" (unchanged: move last_seen_at), "documents" (the collection failed)
    source_id: str
    provider_id: str | None
    documents: list[Document]
    sha256: str | None = None
    data: bytes | None = None
    result: CollectResult | None = None
    read: list[tuple[str, str]] = field(default_factory=list)
    seen_at: datetime | None = None
    last_seen_at: datetime | None = None


@dataclass
class _CollectorState:
    collector: Collector
    status: SourceStatus
    result: CollectResult | None = None
    cache: DocumentCache | None = None
    models: int = 0


@dataclass
class _Secondary:
    catalog: Catalog | None = None
    litellm: list[crosscheck.ExternalPrice] = field(default_factory=list)


class InMemoryRepository:
    def __init__(self, settings: Settings, collectors: list[Collector] | None = None, store: Store | None = None):
        self.settings = settings
        if collectors is None:
            collectors = discover_collectors()
            if settings.collectors is not None:
                collectors = [c for c in collectors if c.id in settings.collectors]
        self._collectors = {
            c.id: _CollectorState(c, SourceStatus(c.id, " ".join(c.urls), "primary")) for c in collectors
        }
        self._secondary = _Secondary()
        self._status: dict[str, SourceStatus] = {}
        if settings.genai_prices_url:
            self._status[genai_prices.SOURCE_ID] = SourceStatus(genai_prices.SOURCE_ID, settings.genai_prices_url,
                                                                "secondary")
        if settings.litellm_url:
            self._status[crosscheck.LITELLM] = SourceStatus(crosscheck.LITELLM, settings.litellm_url, "crosscheck")
        self._served: merge.Served | None = None
        self._attempted = False
        if store is None and settings.database_url:
            store = Store(settings.database_url)
        self._store = store
        self._store_status = StoreStatus(store.backend if store else "memory",
                                         redact(store.url) if store else None)
        self._timelines = self._new_timelines()
        self._changes: list[Change] = []
        self._pending: list[_Write] = []
        self._lock = threading.RLock()  # timelines, changes and pending writes (touched from worker threads)

    def _new_timelines(self) -> dict[str, Timeline]:
        tls = {cid: Timeline(cid, st.collector.provider_id) for cid, st in self._collectors.items()}
        tls[genai_prices.SOURCE_ID] = Timeline(genai_prices.SOURCE_ID, None)
        return tls

    # ---- RateRepository ----
    def ready(self) -> bool:
        return self._served is not None and bool(self._served.catalog.providers)

    def providers(self) -> list[Provider]:
        return list(self._served.catalog.providers.values()) if self._served else []

    def provider(self, provider_id: str) -> Provider | None:
        return self._served.catalog.providers.get(provider_id) if self._served else None

    def find_model(self, provider_id: str, ref: str) -> Model | None:
        provider = self.provider(provider_id)
        return provider.find_model(ref) if provider else None

    def provider_state(self, provider_id: str) -> merge.ProviderState:
        return (self._served.state.get(provider_id) if self._served else None) or merge.ProviderState()

    def external_prices(self) -> list[crosscheck.ExternalPrice]:
        out = list(self._secondary.litellm)
        if self._secondary.catalog is not None:
            out += crosscheck.from_catalog(self._secondary.catalog, genai_prices.SOURCE_ID, merge.SECONDARY_PROVIDER,
                                           datetime.now(UTC).date())
        return out

    def sources(self) -> list[SourceStatus]:
        return [s.status for s in self._collectors.values()] + list(self._status.values())

    def changes(self) -> list[Change]:
        with self._lock:
            return list(self._changes)

    def store_status(self) -> StoreStatus:
        with self._lock:
            st = self._store_status
            st.snapshots = sum(t.snapshots for t in self._timelines.values())
            st.changes = len(self._changes)
            st.pending_writes = len(self._pending)
            st.open = bool(self._store and self._store.is_open)
            st.schema_version = self._store.schema_version if self._store else None
            return StoreStatus(**vars(st))

    # ---- loading ----
    def load(self, source_id: str, body: bytes, seen_at: datetime | None = None) -> None:
        """Parse a secondary document and swap it in (also used by tests with fixture bodies)."""
        self._apply(source_id, Fetched(body))
        self._record_secondary(source_id, body, seen_at or datetime.now(UTC))
        self.rebuild()

    def set_result(self, collector_id: str, result: CollectResult, seen_at: datetime | None = None) -> None:
        """Install a collector result as if it had just been collected, at `seen_at` (default now) (tests)."""
        st = self._collectors[collector_id]
        self._accept(st, result)
        self._record(collector_id, result, seen_at or datetime.now(UTC))
        self.rebuild()

    def _apply(self, source_id: str, fetched: Fetched) -> None:
        status = self._status[source_id]
        if source_id == genai_prices.SOURCE_ID:
            providers = sorted(set(merge.SECONDARY_PROVIDER.values()))
            catalog, warnings = genai_prices.parse(fetched.body, providers)
            records = sum(len(p.models) for p in catalog.providers.values())
            self._secondary.catalog = catalog
        elif source_id == crosscheck.LITELLM:
            prices = crosscheck.parse_litellm(fetched.body)
            records, warnings = len(prices), []
            self._secondary.litellm = prices
        else:
            raise KeyError(source_id)
        mark_loaded(status, fetched, records, warnings)
        log.info("loaded %s: %d records", source_id, records)

    def _accept(self, st: _CollectorState, result: CollectResult) -> None:
        """Keep a collector's result unless it looks broken (too few models, or far fewer than before)."""
        n = len(result.models)
        if n < st.collector.min_models:
            raise CollectError(f"{n} models parsed, fewer than the {st.collector.min_models} expected: "
                               "the source's layout may have changed")
        if st.result is not None and st.models and n < st.models // 2:
            raise CollectError(f"{n} models parsed, under half of the last good result ({st.models})")
        for m in result.models:
            if m.provider_id != st.collector.provider_id:
                raise CollectError(f"model {m.id} has provider {m.provider_id}, not {st.collector.provider_id}")
        st.result, st.models = result, n
        now = datetime.now(UTC)
        st.status.loaded_at = now
        st.status.records = n
        st.status.warnings = result.warnings or None
        st.status.last_error = None
        if st.cache is not None:
            st.status.sha256 = st.cache.digest()

    def rebuild(self) -> None:
        results, since = {}, {}
        with self._lock:
            for cid, st in self._collectors.items():
                tl = self._timelines[cid]
                result = tl.result()
                if result is not None:
                    results[cid] = (st.collector.provider_id, result)
                    since[cid] = tl.since()
        self._served = merge.build(self.settings.providers, results, self._secondary.catalog,
                                   datetime.now(UTC).date(), fallback=self.settings.secondary_fallback,
                                   observed_since=since)

    # ---- snapshots, history and the store ----
    def _record(self, cid: str, result: CollectResult, seen_at: datetime,
                read: list[tuple[str, str]] | None = None, documents: list[Document] | None = None) -> None:
        """A collector's accepted result: fold it into the source's history and write it to the store."""
        data = serialize.dump_result(result)
        sha = serialize.result_sha256(data)
        st = self._collectors[cid]
        with self._lock:
            found = self._timelines[cid].add(sha, result, seen_at, read)
        if found is None:  # the latest snapshot again (re-parsed after a restart, or a page changed cosmetically)
            self._write(_Write("touch", cid, None, documents or [], sha, last_seen_at=seen_at), None)
            return
        self._write(_Write("snapshot", cid, st.collector.provider_id, documents or [], sha, data, result,
                           list(read or []), seen_at), found)

    def _record_secondary(self, source_id: str, body: bytes, seen_at: datetime) -> None:
        """genai-prices: only its document is kept; its snapshots are its document's hash."""
        if source_id != genai_prices.SOURCE_ID:
            return
        sha = hashlib.sha256(body).hexdigest()
        url = self._status[source_id].url if source_id in self._status else source_id
        with self._lock:
            found = self._timelines[source_id].add(sha, None, seen_at, [(url, sha)])
        if found is None:
            self._write(_Write("touch", source_id, None, [], sha, last_seen_at=seen_at), None)
            return
        self._write(_Write("snapshot", source_id, None, [Document(url, body, seen_at)], sha, None, None,
                           [(url, sha)], seen_at), found)

    def _touch(self, source_id: str, seen_at: datetime) -> None:
        """The source's result is unchanged: only its latest snapshot's last_seen_at moves."""
        with self._lock:
            latest = self._timelines[source_id].latest
            if latest is None:
                return
            latest.last_seen_at = max(latest.last_seen_at, seen_at)
            w = _Write("touch", source_id, None, [], latest.sha256, last_seen_at=seen_at)
        self._write(w, None)

    def _write(self, w: _Write, found: list[Change] | None) -> None:
        """Write to the store if it's open and nothing is waiting, else queue the write; then add the changes:
        the store's (with their ids) when it wrote them, else those the timeline found."""
        stored = None
        with self._lock:
            if self._store is not None:
                if self._store.is_open and not self._pending:
                    try:
                        stored = self._write_now(w)
                    except Exception as exc:
                        self._store_failed("write", exc)
                        self._queue(w)
                else:
                    self._queue(w)
            changes = stored if stored is not None else found
            for ch in changes or []:
                if ch.id is None:
                    ch.id = (self._changes[-1].id or 0) + 1 if self._changes else 1
                self._changes.append(ch)

    def _write_now(self, w: _Write) -> list[Change] | None:
        assert self._store is not None
        if w.documents:
            self._store.put_documents(w.documents)
        out = None
        if w.kind == "snapshot":
            out = self._store.record(w.source_id, w.provider_id, w.sha256, w.data, w.result, w.read,
                                     w.seen_at, w.last_seen_at)
        elif w.kind == "touch":
            self._store.touch(w.source_id, w.sha256, w.last_seen_at)
        self._store_status.last_write_at = datetime.now(UTC)
        return out

    def _queue(self, w: _Write) -> None:
        """Keep a write for later. A touch after a waiting write of the same snapshot moves that one's
        last_seen_at instead, so an outage queues one write per change, not one per refresh."""
        if w.kind == "touch":
            for p in reversed(self._pending):
                if p.source_id == w.source_id and p.kind != "documents":
                    if p.sha256 == w.sha256:
                        p.last_seen_at = max(p.last_seen_at or p.seen_at, w.last_seen_at)
                        p.documents += w.documents
                        return
                    break
        self._pending.append(w)

    def _store_failed(self, what: str, exc: Exception) -> None:
        self._store_status.last_error = f"{what}: {type(exc).__name__}: {exc}"[:500]
        log.warning("store %s failed: %s", what, self._store_status.last_error)

    def sync_store(self) -> None:
        """Open the store if it isn't, write what's waiting, and rebuild the history from the store when
        it was just opened or writes were waiting. Blocking: run it in a thread. Never raises."""
        if self._store is None:
            return
        with self._lock:
            opened = not self._store.is_open
            try:
                self._store.open()
            except Exception as exc:
                self._store_failed("open", exc)
                return
            replayed = bool(self._pending)
            while self._pending:
                try:
                    self._write_now(self._pending[0])
                except Exception as exc:
                    self._store_failed("write", exc)
                    return
                self._pending.pop(0)
            if opened or replayed:
                try:
                    self._restore()
                except Exception as exc:
                    self._store_failed("restore", exc)
                    return
            self._store_status.last_error = None
        self.rebuild()

    def _restore(self) -> None:
        """Rebuild every source's history and the change feed from the store (at startup, before the first
        collection), and serve the latest results until the sources are read again."""
        assert self._store is not None
        tls = self._new_timelines()
        skipped = 0
        for snap in self._store.snapshots():
            tl = tls.get(snap.source_id)
            if tl is None:
                continue  # a source no longer configured
            try:
                result = serialize.load_result(snap.result) if snap.result is not None else None
            except Exception as exc:
                skipped += 1
                log.warning("snapshot %d (%s) can't be read, skipped: %s", snap.id, snap.source_id, exc)
                continue
            tl.add(snap.result_sha256, result, snap.first_seen_at, snap.documents)
            tl.latest.last_seen_at = snap.last_seen_at
        changes = self._store.changes()
        sec = tls[genai_prices.SOURCE_ID].latest
        if sec is not None and genai_prices.SOURCE_ID in self._status:
            status = self._status[genai_prices.SOURCE_ID]
            body = self._store.document(sec.sha256)
            if body is not None and status.sha256 != sec.sha256:
                self._apply(genai_prices.SOURCE_ID, Fetched(body))
                status.loaded_at = sec.last_seen_at
        self._timelines, self._changes = tls, changes
        for cid, st in self._collectors.items():
            latest = tls[cid].latest
            if latest is None or latest.result is None:
                continue
            if st.result is None:
                st.result, st.models = latest.result, len(latest.result.models)
                st.status.loaded_at = latest.last_seen_at
                st.status.records = len(latest.result.models)
                st.status.warnings = latest.result.warnings or None
                st.status.sha256 = digest(latest.documents)
        self._store_status.restored_at = datetime.now(UTC)
        log.info("restored %d snapshots and %d changes from the store%s",
                 sum(t.snapshots for t in tls.values()), len(changes),
                 f" ({skipped} unreadable, skipped)" if skipped else "")

    async def _collect(self, st: _CollectorState, client: httpx.AsyncClient) -> bool:
        if st.cache is None:
            st.cache = DocumentCache(client)
        st.cache.begin()
        started = datetime.now(UTC)
        st.status.last_attempt_at = started
        cid = st.collector.id
        try:
            result = await st.collector.collect(st.cache)
            st.status.last_success_at = datetime.now(UTC)
            # Re-parsed when a document changed, or nothing is loaded, or the history was restored from the
            # store and this process hasn't parsed the source yet.
            if st.cache.changed or st.result is None:
                self._accept(st, result)
                await asyncio.to_thread(self._record, cid, result, started, st.cache.read(),
                                        self._documents(st.cache, started))
                log.info("collected %s: %d models", cid, len(result.models))
            else:
                await asyncio.to_thread(self._touch, cid, started)
            return True
        except Exception as exc:  # keep serving the last good result
            st.status.last_error = f"{type(exc).__name__}: {exc}"[:500]
            log.warning("collect %s failed: %s", cid, st.status.last_error)
            # A document a parser rejected is kept too: it's what a fixed parser needs.
            if self._store is not None and (docs := self._documents(st.cache, started)):
                await asyncio.to_thread(self._write, _Write("documents", cid, st.collector.provider_id, docs), None)
            return False

    def _documents(self, cache: DocumentCache, at: datetime) -> list[Document]:
        if self._store is None:
            return []
        return [Document(url, body, at) for url, body in cache.new_documents()]

    async def refresh(self, client: httpx.AsyncClient) -> bool:
        """Fetch every source once and rebuild. True when all succeeded."""
        ok = True
        await asyncio.to_thread(self.sync_store)
        for source_id, status in self._status.items():
            try:
                now = datetime.now(UTC)
                fetched = await fetch(client, status)
                if fetched is not None:
                    await asyncio.to_thread(self._apply, source_id, fetched)
                    await asyncio.to_thread(self._record_secondary, source_id, fetched.body, now)
                elif source_id == genai_prices.SOURCE_ID:
                    await asyncio.to_thread(self._touch, source_id, now)
            except Exception as exc:
                ok = False
                status.last_error = f"{type(exc).__name__}: {exc}"[:500]
                log.warning("refresh %s failed: %s", source_id, status.last_error)
        results = await asyncio.gather(*(self._collect(st, client) for st in self._collectors.values()))
        ok = ok and all(results)
        self.rebuild()
        return ok

    def _store_waiting(self) -> bool:
        """The database is configured but not open, or writes are waiting for it."""
        return self._store is not None and (not self._store.is_open or bool(self._pending))

    async def wait(self, seconds: float) -> None:
        """Sleep until the next refresh. Meanwhile, while the database is down or writes wait for it, try it
        again every retry_seconds, so it catches up within a minute of coming back, not at the next refresh."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + seconds
        while (left := deadline - loop.time()) > 0:
            if not self._store_waiting():
                await asyncio.sleep(left)
                return
            await asyncio.sleep(min(left, self.settings.retry_seconds))
            await asyncio.to_thread(self.sync_store)

    async def run(self) -> None:
        """Refresh forever: every refresh_seconds; every retry_seconds while nothing has loaded yet. A source
        that keeps failing is retried on the normal cycle, so it can't make the
        service hammer the others. The database is retried every retry_seconds while it's down (wait)."""
        await asyncio.to_thread(self.sync_store)  # the stored history first, before the first collection
        async with http_client(self.settings.http_timeout, self.settings.ca_bundle, self.settings.user_agent) as client:
            while True:
                await self.refresh(client)
                await self.wait(self.settings.refresh_seconds if self.ready() else self.settings.retry_seconds)
