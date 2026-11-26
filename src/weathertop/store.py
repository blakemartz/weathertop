"""Durable storage for what the collectors read and parsed: Postgres in a deployment
(`WEATHERTOP_DATABASE_URL=postgresql+psycopg://…`), SQLite in the offline tests.

- `documents`: every source document, by the sha256 of its body (gzip-compressed), so an unchanged page adds
  nothing. Stored when first fetched, whether or not it parsed: a document a parser rejected is what a fixed
  parser needs.
- `snapshots`: one row per distinct result of a source, in a row (serialize.py). A result equal to the latest
  only moves that row's `last_seen_at`, so "this price held from A to at least B" is on record. A secondary
  source (genai-prices) keeps only its document: `result` is null and `result_sha256` is the document's.
- `changes`: the change feed, made on write by comparing a source's new snapshot with its previous one
  (history.diff).

The store is synchronous (SQLAlchemy Core); the repository calls it through asyncio.to_thread and serialises
calls with a lock. It doesn't serve: the repository folds the snapshots into memory at startup (history.py)
and keeps writing here.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import (
    Column,
    Date,
    DateTime,
    Engine,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    func,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.engine import make_url
from sqlalchemy.pool import StaticPool

from . import history, migrations, serialize
from .collector import CollectResult

# The tables as store.py uses them; migrations.py creates them (tests/test_store.py checks they agree).
_md = MetaData()
documents = Table(
    "documents", _md,
    Column("sha256", String(64), primary_key=True),
    Column("url", Text), Column("encoding", String(16)), Column("size", Integer), Column("body", LargeBinary),
    Column("first_fetched_at", DateTime(timezone=True)),
)
snapshots = Table(
    "snapshots", _md,
    Column("id", Integer, primary_key=True), Column("source_id", String(64)), Column("result_sha256", String(64)),
    Column("result", Text), Column("documents", Text),
    Column("first_seen_at", DateTime(timezone=True)), Column("last_seen_at", DateTime(timezone=True)),
)
changes = Table(
    "changes", _md,
    Column("id", Integer, primary_key=True), Column("detected_at", DateTime(timezone=True)),
    Column("snapshot_id", Integer), Column("source_id", String(64)), Column("provider_id", String(64)),
    Column("kind", String(32)), Column("model_id", Text), Column("effective_from", Date),
    Column("before", Text), Column("after", Text),
)

_MIGRATION_LOCK = 0x5754  # "WT": a Postgres advisory lock id, so two pods never migrate at once


def _utc(ts: datetime) -> datetime:
    """SQLite returns naive datetimes: they were written in UTC."""
    return ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts.astimezone(UTC)


def _json(value) -> str | None:
    return None if value is None else json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass(frozen=True)
class Document:
    url: str
    body: bytes
    fetched_at: datetime

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.body).hexdigest()


@dataclass
class StoredSnapshot:
    id: int
    source_id: str
    result_sha256: str
    result: bytes | None
    documents: list[tuple[str, str]]
    first_seen_at: datetime
    last_seen_at: datetime


def redact(url: str) -> str:
    """The URL without its password, for logs and GET /v1/sources."""
    return make_url(url).render_as_string(hide_password=True)


class Store:
    def __init__(self, url: str):
        self.url = url
        self._engine: Engine | None = None
        self._lock = threading.RLock()
        self.schema_version: int | None = None

    @property
    def backend(self) -> str:
        return make_url(self.url).get_backend_name()

    @property
    def is_open(self) -> bool:
        return self._engine is not None

    def open(self) -> None:
        """Connect and migrate. Raises if the database can't be reached; call again to retry."""
        with self._lock:
            if self._engine is not None:
                return
            url = make_url(self.url)
            kwargs: dict = {"pool_pre_ping": True}
            if url.get_backend_name() == "sqlite" and url.database in (None, "", ":memory:"):
                # One in-memory database shared by every thread (the tests).
                kwargs = {"poolclass": StaticPool, "connect_args": {"check_same_thread": False}}
            engine = create_engine(url, **kwargs)
            try:
                with engine.begin() as conn:
                    if engine.dialect.name == "postgresql":
                        conn.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": _MIGRATION_LOCK})
                    self.schema_version = migrations.migrate(conn)
            except Exception:
                engine.dispose()
                raise
            self._engine = engine

    def close(self) -> None:
        with self._lock:
            if self._engine is not None:
                self._engine.dispose()
                self._engine = None

    def _begin(self):
        if self._engine is None:
            raise RuntimeError("store not open")
        return self._engine.begin()

    # ---- writes ----
    def put_documents(self, docs: Iterable[Document]) -> int:
        """Store the documents not already stored; returns how many were new."""
        docs = {d.sha256: d for d in docs}
        if not docs:
            return 0
        with self._lock, self._begin() as conn:
            have = set(conn.execute(select(documents.c.sha256).where(documents.c.sha256.in_(list(docs)))).scalars())
            rows = [{"sha256": sha, "url": d.url, "encoding": "gzip", "size": len(d.body),
                     "body": gzip.compress(d.body, mtime=0), "first_fetched_at": d.fetched_at}
                    for sha, d in docs.items() if sha not in have]
            if rows:
                conn.execute(insert(documents), rows)
            return len(rows)

    def record(self, source_id: str, provider_id: str | None, sha256: str, data: bytes | None,
               result: CollectResult | None, docs: list[tuple[str, str]], seen_at: datetime,
               last_seen_at: datetime | None = None) -> list[history.Change] | None:
        """Record a source's result, first seen at `seen_at` and last at `last_seen_at` (default the same). Equal
        to its latest snapshot: move that one's last_seen_at and return None. Else add a snapshot and the
        changes from the previous one (with their ids), and return them."""
        last_seen_at = last_seen_at or seen_at
        with self._lock, self._begin() as conn:
            latest = conn.execute(
                select(snapshots.c.id, snapshots.c.result_sha256, snapshots.c.result, snapshots.c.last_seen_at)
                .where(snapshots.c.source_id == source_id).order_by(snapshots.c.id.desc()).limit(1)).first()
            if latest is not None and latest.result_sha256 == sha256:
                if last_seen_at > _utc(latest.last_seen_at):
                    conn.execute(update(snapshots).where(snapshots.c.id == latest.id)
                                 .values(last_seen_at=last_seen_at))
                return None
            snapshot_id = conn.execute(insert(snapshots).values(
                source_id=source_id, result_sha256=sha256, result=data.decode() if data is not None else None,
                documents=_json([list(d) for d in docs]), first_seen_at=seen_at, last_seen_at=last_seen_at,
            )).inserted_primary_key[0]
            found: list[history.Change] = []
            if latest is not None and latest.result is not None and result is not None:
                before = serialize.load_result(latest.result)
                found = history.diff(provider_id or "", source_id, before, result, seen_at)
            for ch in found:
                ch.id = conn.execute(insert(changes).values(
                    detected_at=ch.detected_at, snapshot_id=snapshot_id, source_id=ch.source_id,
                    provider_id=ch.provider_id, kind=ch.kind, model_id=ch.model_id,
                    effective_from=ch.effective_from, before=_json(ch.before), after=_json(ch.after),
                )).inserted_primary_key[0]
            return found

    def touch(self, source_id: str, sha256: str, last_seen_at: datetime) -> bool:
        """Move last_seen_at of the source's latest snapshot, if it is `sha256` (else nothing: False)."""
        with self._lock, self._begin() as conn:
            latest = conn.execute(select(snapshots.c.id, snapshots.c.result_sha256, snapshots.c.last_seen_at)
                                  .where(snapshots.c.source_id == source_id)
                                  .order_by(snapshots.c.id.desc()).limit(1)).first()
            if latest is None or latest.result_sha256 != sha256:
                return False
            if last_seen_at > _utc(latest.last_seen_at):
                conn.execute(update(snapshots).where(snapshots.c.id == latest.id).values(last_seen_at=last_seen_at))
            return True

    # ---- reads ----
    def snapshots(self) -> Iterator[StoredSnapshot]:
        """Every snapshot, oldest first. Streams: a result is a few hundred KB."""
        with self._lock, self._begin() as conn:
            rows = conn.execution_options(yield_per=50).execute(select(snapshots).order_by(snapshots.c.id))
            for r in rows:
                yield StoredSnapshot(r.id, r.source_id, r.result_sha256,
                                     r.result.encode() if r.result is not None else None,
                                     [tuple(d) for d in json.loads(r.documents)],
                                     _utc(r.first_seen_at), _utc(r.last_seen_at))

    def changes(self) -> list[history.Change]:
        with self._lock, self._begin() as conn:
            rows = conn.execute(select(changes).order_by(changes.c.id)).all()
        return [history.Change(
            detected_at=_utc(r.detected_at), source_id=r.source_id, provider_id=r.provider_id, kind=r.kind,
            model_id=r.model_id, effective_from=r.effective_from,
            before=json.loads(r.before) if r.before else None, after=json.loads(r.after) if r.after else None,
            id=r.id) for r in rows]

    def document(self, sha256: str) -> bytes | None:
        with self._lock, self._begin() as conn:
            row = conn.execute(select(documents.c.encoding, documents.c.body)
                               .where(documents.c.sha256 == sha256)).first()
        if row is None:
            return None
        if row.encoding != "gzip":
            raise ValueError(f"document {sha256}: unknown encoding {row.encoding!r}")
        return gzip.decompress(row.body)

    def counts(self) -> dict[str, int]:
        with self._lock, self._begin() as conn:
            return {t.name: conn.execute(select(func.count()).select_from(t)).scalar() or 0
                    for t in (documents, snapshots, changes)}
