"""The store (store.py, migrations.py), and the repository's history surviving a restart.

On SQLite; with WEATHERTOP_TEST_DATABASE_URL (scripts/run.sh test --postgres) the tests taking `db_url` also run on
that Postgres, whose tables they drop first.
"""

import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, inspect, text

from weathertop import migrations, serialize
from weathertop import store as store_mod
from weathertop.collector import CollectResult
from weathertop.repo import InMemoryRepository
from weathertop.settings import Settings
from weathertop.store import Document, Store

from .conftest import fixture_bytes
from .test_merge import FakeCollector, primary_model

D = Decimal
T0 = datetime(2026, 11, 16, 12, tzinfo=UTC)


POSTGRES = os.environ.get("WEATHERTOP_TEST_DATABASE_URL")


@pytest.fixture(params=["sqlite"] + (["postgres"] if POSTGRES else []))
def db_url(request, tmp_path):
    if request.param == "sqlite":
        return f"sqlite:///{tmp_path / 'weathertop.sqlite'}"
    engine = create_engine(POSTGRES)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS changes, snapshots, documents, schema_version CASCADE"))
    engine.dispose()
    return POSTGRES


@pytest.fixture
def store(db_url):
    s = Store(db_url)
    s.open()
    yield s
    s.close()


def result(price: str, mid: str = "gpt-4o") -> CollectResult:
    return CollectResult(models=[primary_model(mid, input_mtok=price, output_mtok="10")])


def record(store: Store, res: CollectResult, seen_at: datetime, source: str = "fake-openai"):
    data = serialize.dump_result(res)
    return store.record(source, "openai", serialize.result_sha256(data), data, res, [("https://x.test/a", "0" * 64)],
                        seen_at)


# ---- schema ----------------------------------------------------------------------------------------------


def test_migrations_are_idempotent_and_match_the_store_tables(db_url):
    engine = create_engine(db_url)
    with engine.begin() as conn:
        assert migrations.migrate(conn) == len(migrations.STEPS)
    with engine.begin() as conn:
        assert migrations.migrate(conn) == len(migrations.STEPS)
        assert migrations.current(conn) == len(migrations.STEPS)
    insp = inspect(engine)
    for table in (store_mod.documents, store_mod.snapshots, store_mod.changes):
        assert {c["name"] for c in insp.get_columns(table.name)} == set(table.c.keys()), table.name


def test_a_database_newer_than_the_code_is_refused(db_url):
    engine = create_engine(db_url)
    with engine.begin() as conn:
        migrations.migrate(conn)
        conn.execute(migrations._version.insert().values(version=99, applied_at=T0))
    with pytest.raises(RuntimeError, match="newer"), engine.begin() as conn:
        migrations.migrate(conn)


# ---- documents and snapshots -----------------------------------------------------------------------------


def test_documents_are_content_addressed_and_compressed(store):
    body = b"# Pricing\n" * 1000
    doc = Document("https://x.test/pricing.md", body, T0)
    assert store.put_documents([doc]) == 1
    assert store.put_documents([doc, Document("https://x.test/other-url.md", body, T0)]) == 0  # same body
    assert store.document(doc.sha256) == body
    assert store.document("f" * 64) is None
    assert store.counts()["documents"] == 1


def test_an_unchanged_result_only_moves_last_seen(store):
    assert record(store, result("2.5"), T0) == []
    assert record(store, result("2.5"), T0 + timedelta(hours=1)) is None
    assert store.touch("fake-openai", serialize.result_sha256(serialize.dump_result(result("2.5"))),
                       T0 + timedelta(hours=2))
    assert not store.touch("fake-openai", "0" * 64, T0 + timedelta(hours=3))  # not the latest: nothing
    (snap,) = list(store.snapshots())
    assert (snap.first_seen_at, snap.last_seen_at) == (T0, T0 + timedelta(hours=2))
    assert serialize.load_result(snap.result) == result("2.5")
    assert snap.documents == [("https://x.test/a", "0" * 64)]


def test_a_changed_result_adds_a_snapshot_and_its_changes(store):
    record(store, result("2.5"), T0)
    (ch,) = record(store, result("3"), T0 + timedelta(days=1))
    assert (ch.kind, ch.model_id, ch.effective_from, ch.id) == ("price_changed", "gpt-4o", date(2026, 11, 17), 1)
    (back,) = store.changes()
    assert back == ch
    assert back.after["prices"]["input_mtok"]["base"] == "3"
    assert store.counts() == {"documents": 0, "snapshots": 2, "changes": 1}


def test_the_password_is_not_shown():
    assert store_mod.redact("postgresql+psycopg://weathertop:s3cret@db:5432/weathertop") == "postgresql+psycopg://weathertop:***@db:5432/weathertop"


# ---- the repository with a store -------------------------------------------------------------------------


def _repo(url: str) -> InMemoryRepository:
    repo = InMemoryRepository(Settings(refresh_on_start=False, litellm_url="", database_url=url),
                              collectors=[FakeCollector()])
    repo.sync_store()
    return repo


def test_the_store_url_is_shown_only_when_turned_on(db_url):
    from fastapi.testclient import TestClient

    from weathertop.api import create_app

    for show, expect in ((False, None), (True, store_mod.redact(db_url))):
        settings = Settings(refresh_on_start=False, litellm_url="", database_url=db_url, show_store_url=show)
        with TestClient(create_app(settings, _repo(db_url))) as c:
            store = c.get("/v1/sources").json()["store"]
        assert (store["backend"], store["url"]) == (Store(db_url).backend, expect)


def test_history_survives_a_restart(db_url):
    url = db_url
    repo = _repo(url)
    repo.load("genai-prices", fixture_bytes("genai-prices-v2.json"), T0)
    # genai-prices has gpt-4o at 2.5 / 10: a disagreeing primary price starts the day it was first observed.
    repo.set_result("fake-openai", result("3"), T0)
    repo.set_result("fake-openai", result("3"), T0 + timedelta(hours=1))  # unchanged
    repo.set_result("fake-openai", result("4"), T0 + timedelta(days=2))
    assert [c.kind for c in repo.changes()] == ["price_changed"]
    st = repo.store_status()
    assert (st.backend, st.open, st.snapshots, st.pending_writes, st.last_error) == (
        Store(url).backend, True, 3, 0, None)

    # A new process: the history is back before any collection, genai-prices' too.
    again = _repo(url)
    assert again.ready()
    m = again.find_model("openai", "gpt-4o")
    versions = [(v.effective_from, v.prices["input_mtok"].base, v.basis, v.source) for v in m.versions()]
    assert versions[-2:] == [(date(2026, 11, 16), D(3), "observed", "fake-openai"),
                             (date(2026, 11, 18), D(4), "observed", "fake-openai")]
    assert versions[0][3] == "genai-prices"  # older history from the secondary, restored from its document
    assert [(c.kind, c.id) for c in again.changes()] == [("price_changed", 1)]
    restored = next(s for s in again.sources() if s.id == "fake-openai")
    assert restored.loaded_at == T0 + timedelta(days=2) and restored.records == 1
    assert again.store_status().restored_at is not None

    # The first collection after the restart finds the same result: no new snapshot.
    again.set_result("fake-openai", result("4"), T0 + timedelta(days=3))
    assert again.store_status().snapshots == 3


def test_database_down_at_start_serves_from_memory_and_catches_up(tmp_path):
    missing = tmp_path / "not-yet"
    url = f"sqlite:///{missing / 'weathertop.sqlite'}"
    repo = _repo(url)  # the directory doesn't exist: the open fails
    st = repo.store_status()
    assert not st.open and "open" in st.last_error
    repo.set_result("fake-openai", result("3"), T0)
    repo.set_result("fake-openai", result("3"), T0 + timedelta(hours=1))
    repo.set_result("fake-openai", result("4"), T0 + timedelta(days=1))
    assert repo.ready() and repo.find_model("openai", "gpt-4o").prices_at(date(2026, 11, 17))["input_mtok"].base == 4
    assert repo.store_status().pending_writes == 2  # the touch went onto the first snapshot's write
    assert [c.id for c in repo.changes()] == [1]  # numbered in memory meanwhile

    missing.mkdir()
    repo.sync_store()
    st = repo.store_status()
    assert (st.open, st.pending_writes, st.last_error, st.snapshots) == (True, 0, None, 2)
    check = Store(url)
    check.open()
    first, second = list(check.snapshots())
    assert (first.first_seen_at, first.last_seen_at) == (T0, T0 + timedelta(hours=1))
    assert second.first_seen_at == T0 + timedelta(days=1)
    assert [c.kind for c in check.changes()] == ["price_changed"]
    check.close()


def test_without_a_store_history_is_kept_in_memory():
    repo = InMemoryRepository(Settings(refresh_on_start=False, litellm_url=""), collectors=[FakeCollector()])
    repo.set_result("fake-openai", result("3"), T0)
    repo.set_result("fake-openai", result("4"), T0 + timedelta(days=1))
    assert repo.store_status().backend == "memory"
    assert [c.kind for c in repo.changes()] == ["price_changed"]
    m = repo.find_model("openai", "gpt-4o")
    assert m.prices_at(date(2026, 11, 16))["input_mtok"].base == 3
    assert m.prices_at(date(2026, 11, 17))["input_mtok"].base == 4


def test_a_database_that_comes_back_is_caught_up_before_the_next_refresh(tmp_path):
    import asyncio
    import dataclasses

    missing = tmp_path / "not-yet"
    repo = _repo(f"sqlite:///{missing / 'weathertop.sqlite'}")
    repo.settings = dataclasses.replace(repo.settings, retry_seconds=0.01)
    repo.set_result("fake-openai", result("3"), T0)
    assert repo.store_status().pending_writes == 1

    async def database_back_soon():
        waiting = asyncio.create_task(repo.wait(3600))  # an hour to the next refresh
        await asyncio.sleep(0.05)
        missing.mkdir()  # the database comes up
        for _ in range(200):
            if repo.store_status().open:
                break
            await asyncio.sleep(0.01)
        st = repo.store_status()
        assert (st.open, st.pending_writes, st.snapshots) == (True, 0, 1)
        assert not waiting.done()  # caught up, and still waiting for the refresh
        waiting.cancel()

    asyncio.run(database_back_soon())
