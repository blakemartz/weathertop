"""The database schema, as numbered migration steps.

`migrate(conn)` applies every step above the version recorded in `schema_version`, in order, each in the
caller's transaction. A step is frozen once released: change the schema by adding a step, never by editing
one. Steps use SQLAlchemy's DDL constructs, so the same step runs on Postgres and on SQLite (the offline tests).
store.py declares the tables it queries; tests/test_store.py checks they match what the steps create.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import (
    Column,
    Connection,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    inspect,
    select,
)


def _step1(conn: Connection) -> None:
    """documents, snapshots and changes."""
    md = MetaData()
    Table(
        "documents", md,
        Column("sha256", String(64), primary_key=True),  # of the body as fetched (before compression)
        Column("url", Text, nullable=False),
        Column("encoding", String(16), nullable=False),  # how `body` is stored: "gzip"
        Column("size", Integer, nullable=False),  # bytes as fetched
        Column("body", LargeBinary, nullable=False),
        Column("first_fetched_at", DateTime(timezone=True), nullable=False),
    )
    Table(
        "snapshots", md,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("source_id", String(64), nullable=False),
        Column("result_sha256", String(64), nullable=False),  # of `result`; a secondary source: of its document
        Column("result", Text),  # serialize.dump_result; null for a secondary source
        Column("documents", Text, nullable=False),  # JSON [[url, sha256], ...]: what was read for it
        Column("first_seen_at", DateTime(timezone=True), nullable=False),
        Column("last_seen_at", DateTime(timezone=True), nullable=False),
        Index("snapshots_source", "source_id", "id"),
    )
    Table(
        "changes", md,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("detected_at", DateTime(timezone=True), nullable=False),
        Column("snapshot_id", Integer, ForeignKey("snapshots.id"), nullable=False),
        Column("source_id", String(64), nullable=False),
        Column("provider_id", String(64), nullable=False),
        Column("kind", String(32), nullable=False),
        Column("model_id", Text),
        Column("effective_from", Date),
        Column("before", Text),  # JSON
        Column("after", Text),
        Index("changes_detected", "detected_at"),
        Index("changes_provider", "provider_id", "id"),
    )
    md.create_all(conn)


STEPS: list[Callable[[Connection], None]] = [_step1]

_version = Table(
    "schema_version", MetaData(),
    Column("version", Integer, primary_key=True),
    Column("applied_at", DateTime(timezone=True), nullable=False),
)


def current(conn: Connection) -> int:
    if not inspect(conn).has_table("schema_version"):
        return 0
    return conn.execute(select(_version.c.version).order_by(_version.c.version.desc()).limit(1)).scalar() or 0


def migrate(conn: Connection) -> int:
    """Apply the missing steps; returns the schema version. Refuses a database newer than this code."""
    _version.create(conn, checkfirst=True)
    have = current(conn)
    if have > len(STEPS):
        raise RuntimeError(f"database schema version {have} is newer than this code's ({len(STEPS)})")
    for n, step in enumerate(STEPS[have:], start=have + 1):
        step(conn)
        conn.execute(_version.insert().values(version=n, applied_at=datetime.now(UTC)))
    return len(STEPS)
