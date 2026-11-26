"""Fetching sources: conditional GETs (ETag / Last-Modified), file:// for local runs and tests, and the
status of each source for GET /v1/sources.

A fetched document is parsed and held in memory (repo.py); with a store (store.py) each new document is also
kept, by content hash.
"""

from __future__ import annotations

import hashlib
import os
import re
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx


@dataclass
class SourceStatus:
    id: str
    url: str
    role: str  # "rates" (served) or "crosscheck" (compared in /v1/drift)
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None  # last fetch that returned a document or 304
    loaded_at: datetime | None = None  # when the document now in memory was fetched
    etag: str | None = None
    last_modified: str | None = None
    sha256: str | None = None  # of the document now in memory
    last_error: str | None = None
    records: int | None = None
    warnings: list[str] | None = None


SYSTEM_CA_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"


def ssl_context(ca_bundle: str | None = None) -> ssl.SSLContext:
    """Trust `ca_bundle`, else $SSL_CERT_FILE, else the system store (Debian path; the python:3.13-slim
    image has it). Not certifi: behind a TLS-inspecting proxy only the system store (or an egress CA bundle
    given as WEATHERTOP_CA_BUNDLE) trusts the proxy's certificates."""
    cafile = ca_bundle or os.environ.get("SSL_CERT_FILE")
    if not cafile and os.path.exists(SYSTEM_CA_BUNDLE):
        cafile = SYSTEM_CA_BUNDLE
    return ssl.create_default_context(cafile=cafile)


USER_AGENT = "weathertop/0"


def http_client(timeout: float, ca_bundle: str | None, user_agent: str = USER_AGENT) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=timeout,
        verify=ssl_context(ca_bundle),
        follow_redirects=True,
        headers={"User-Agent": user_agent},
    )


@dataclass(frozen=True)
class Fetched:
    body: bytes
    etag: str | None = None
    last_modified: str | None = None


async def fetch(client: httpx.AsyncClient, status: SourceStatus) -> Fetched | None:
    """The document, or None when unchanged since the one in memory (304, or the same bytes).

    Validators (ETag, Last-Modified) are only remembered once the document has been parsed and loaded
    (mark_loaded), so a document that failed to parse is fetched in full again next time. Raises on failure.
    """
    now = datetime.now(UTC)
    status.last_attempt_at = now
    url = urlparse(status.url)
    if url.scheme == "file":
        body = Path(url.path).read_bytes()
        digest = hashlib.sha256(body).hexdigest()
        status.last_success_at = now
        if digest == status.sha256:
            return None
        return Fetched(body)

    headers = {}
    if status.etag:
        headers["If-None-Match"] = status.etag
    if status.last_modified:
        headers["If-Modified-Since"] = status.last_modified
    resp = await client.get(status.url, headers=headers)
    if resp.status_code == 304:
        status.last_success_at = now
        return None
    resp.raise_for_status()
    status.last_success_at = now
    body = resp.content
    if hashlib.sha256(body).hexdigest() == status.sha256:
        return None  # no validators, same bytes
    return Fetched(body, resp.headers.get("ETag"), resp.headers.get("Last-Modified"))


def mark_loaded(status: SourceStatus, fetched: Fetched, records: int, warnings: list[str]) -> None:
    status.loaded_at = status.last_success_at or datetime.now(UTC)
    status.sha256 = hashlib.sha256(fetched.body).hexdigest()
    status.etag = fetched.etag
    status.last_modified = fetched.last_modified
    status.records = records
    status.warnings = warnings or None
    status.last_error = None


# ---- documents for primary collectors ------------------------------------------------------------------

_IMMUTABLE = re.compile(r"/[0-9a-f]{40}/")  # content-addressed (a git sha in the path): never changes


@dataclass
class _Doc:
    body: bytes
    etag: str | None
    last_modified: str | None


class DocumentCache:
    """The `fetch` a collector gets: conditional GETs with the last body kept in memory, file:// URLs, and
    URLs with a git sha in the path fetched only once. `changed` says whether any document differed from
    the cached copy since `begin()`, so an unchanged source isn't parsed again."""

    def __init__(self, client: httpx.AsyncClient):
        self.client = client
        self._docs: dict[str, _Doc] = {}
        self.changed = False
        self.urls: list[str] = []
        self.new: dict[str, _Doc] = {}

    def begin(self) -> None:
        self.changed = False
        self.urls = []
        self.new: dict[str, _Doc] = {}  # documents whose body differed from the cached copy in this run

    async def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        cached = self._docs.get(url)
        if cached is not None and _IMMUTABLE.search(url):
            return cached.body
        parsed = urlparse(url)
        if parsed.scheme == "file":
            body = Path(parsed.path).read_bytes()
            self._store(url, cached, _Doc(body, None, None))
            return body
        headers = {}
        if cached is not None:
            if cached.etag:
                headers["If-None-Match"] = cached.etag
            if cached.last_modified:
                headers["If-Modified-Since"] = cached.last_modified
        resp = await self.client.get(url, headers=headers)
        if resp.status_code == 304 and cached is not None:
            return cached.body
        resp.raise_for_status()
        doc = _Doc(resp.content, resp.headers.get("ETag"), resp.headers.get("Last-Modified"))
        self._store(url, cached, doc)
        return doc.body

    def _store(self, url: str, old: _Doc | None, new: _Doc) -> None:
        if old is None or old.body != new.body:
            self.changed = True
            self.new[url] = new
        self._docs[url] = new

    def read(self) -> list[tuple[str, str]]:
        """(url, sha256 of its body) for each document read in the last run, in order."""
        out = []
        for url in dict.fromkeys(self.urls):
            doc = self._docs.get(url)
            if doc is not None:
                out.append((url, hashlib.sha256(doc.body).hexdigest()))
        return out

    def new_documents(self) -> list[tuple[str, bytes]]:
        """(url, body) for each document that was new or changed in the last run."""
        return [(url, d.body) for url, d in self.new.items()]

    def digest(self) -> str:
        """Of the documents read in the last run, for GET /v1/sources."""
        return digest(self.read())


def digest(documents: list[tuple[str, str]]) -> str:
    """One hash over (url, body sha256) pairs: what a primary source's `sha256` in GET /v1/sources means."""
    h = hashlib.sha256()
    for url, sha in documents:
        h.update(url.encode())
        h.update(bytes.fromhex(sha))
    return h.hexdigest()
