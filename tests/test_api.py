"""The HTTP API, on the fixture data."""

from decimal import Decimal

from fastapi.testclient import TestClient

from weathertop.api import create_app
from weathertop.collector import CollectResult
from weathertop.repo import InMemoryRepository
from weathertop.settings import Settings

from .conftest import fixture_bytes
from .test_merge import FakeCollector, primary_model

PROBLEM = "application/problem+json"


def test_providers(client):
    r = client.get("/v1/providers")
    assert r.status_code == 200
    body = r.json()
    assert {p["id"] for p in body["providers"]} == {"openai", "anthropic", "google", "github-copilot", "xai",
                                                    "typesafe"}
    assert [m["id"] for m in body["meta"]["sources"]] == ["genai-prices"]
    assert len(body["meta"]["sources"][0]["sha256"]) == 64
    copilot = next(p for p in body["providers"] if p["id"] == "github-copilot")
    assert copilot["fallback"] is True and copilot["sources"] == ["genai-prices"]


def test_models_and_unknown_provider(client):
    r = client.get("/v1/providers/google/models")
    assert any(m["id"] == "gemini-2.5-pro" for m in r.json()["models"])
    r = client.get("/v1/providers/devin/models")
    assert r.status_code == 404
    assert r.headers["content-type"] == PROBLEM
    assert r.json()["code"] == "unknown_provider"


def test_rates_for_a_model_as_of_dates(client):
    before = client.get("/v1/rates", params={"provider": "anthropic", "model": "claude-opus-4-6",
                                             "as_of": "2026-02-01"}).json()["rates"][0]
    after = client.get("/v1/rates", params={"provider": "anthropic", "model": "claude-opus-4-6",
                                            "as_of": "2026-11-16"}).json()["rates"][0]
    inp = next(p for p in before["version"]["prices"] if p["dimension"] == "input_tokens")
    assert inp == {"dimension": "input_tokens", "price_key": "input_mtok", "unit": "tokens", "per": 1000000,
                   "price": "5", "tiers": [{"above_input_tokens": 200000, "price": "10"}]}
    assert before["version"]["effective_to"] == "2026-03-13"
    assert after["version"]["effective_from"] == "2026-10-14"
    assert after["version"]["variants"][0]["when"] == {"processing": "batch"}


def test_rates_match_dated_model_ids(client):
    r = client.get("/v1/rates", params={"provider": "openai", "model": "gpt-4o-2024-08-06"})
    card = r.json()["rates"][0]
    assert card["model"] == "gpt-4o"
    assert card["requested"] == "gpt-4o-2024-08-06"


def test_rates_all_and_errors(client):
    r = client.get("/v1/rates", params={"provider": "github-copilot"})
    assert len(r.json()["rates"]) > 20
    assert client.get("/v1/rates", params={"model": "gpt-4o"}).json()["code"] == "invalid_request"
    r = client.get("/v1/rates", params={"provider": "openai", "model": "nope"})
    assert (r.status_code, r.json()["code"]) == (404, "unknown_model")
    r = client.get("/v1/rates", params={"as_of": "yesterday"})
    assert (r.status_code, r.json()["code"]) == (422, "invalid_request")
    assert r.headers["content-type"] == PROBLEM


def test_history(client):
    r = client.get("/v1/providers/google/models/gemini-3.7-flash/history")
    versions = r.json()["versions"]
    assert [v["effective_from"] for v in versions] == [None, "2027-01-01"]
    assert [v["status"] for v in versions][-1] == "scheduled"


def test_estimates_batch(client):
    items = [
        # Long context (>200k input tokens) on 2026-02-01: every token at the tier rate.
        {"id": "a", "provider": "anthropic", "model": "claude-opus-4-6", "timestamp": "2026-02-01T10:00:00Z",
         "usage": {"input_tokens": 250000, "output_tokens": 1000}},
        # The same once the tier has ended.
        {"id": "b", "provider": "anthropic", "model": "claude-opus-4-6", "timestamp": "2026-11-01",
         "usage": {"input_tokens": 250000, "output_tokens": 1000}},
        # Batch from 2026-10-14: half price.
        {"id": "c", "provider": "anthropic", "model": "claude-opus-4-6", "timestamp": "2026-11-01",
         "usage": {"input_tokens": 1000000}, "price_context": {"processing": "batch"}},
        {"id": "d", "provider": "openai", "model": "not-a-model", "usage": {"input_tokens": 1}},
        {"id": "e", "provider": "openai", "model": "gpt-4o", "usage": {"bogus_tokens": 1}},
        # No web search price on gpt-3.5-turbo: reported, not silently zero.
        {"id": "f", "provider": "openai", "model": "gpt-3.5-turbo",
         "usage": {"input_tokens": 1000000, "web_searches": 2}},
    ]
    r = client.post("/v1/estimates", json={"items": items})
    assert r.status_code == 200
    out = {i["id"]: i for i in r.json()["items"]}
    assert Decimal(out["a"]["total"]) == Decimal("2.5375")  # 250k * $10/M + 1k * $37.5/M
    assert out["a"]["lines"][0]["tier_above_input_tokens"] == 200000
    assert Decimal(out["b"]["total"]) == Decimal("1.275")  # 250k * $5/M + 1k * $25/M
    assert Decimal(out["c"]["total"]) == Decimal("2.5")
    assert out["d"]["error"]["code"] == "unknown_model"
    assert out["e"]["error"]["code"] == "invalid_request"
    assert out["f"]["unpriced"] == ["web_searches"] and out["f"]["warnings"]
    assert r.json()["errors"] == 2
    assert Decimal(r.json()["total"]) == sum(Decimal(out[k]["total"]) for k in "abcf")


def test_estimates_warn_when_variant_does_not_apply(client):
    # Batch prices for claude-opus-4-6 are only recorded from 2026-10-14.
    r = client.post("/v1/estimates", json={"items": [
        {"provider": "anthropic", "model": "claude-opus-4-6", "timestamp": "2026-06-01",
         "usage": {"input_tokens": 1000000}, "price_context": {"processing": "batch"}}]})
    item = r.json()["items"][0]
    assert Decimal(item["total"]) == Decimal("5")
    assert any("standard rates used" in w for w in item["warnings"])


def test_estimates_validation(client):
    r = client.post("/v1/estimates", json={"items": [{"provider": "openai", "model": "gpt-4o",
                                                       "usage": {"input_tokens": -1}}]})
    assert (r.status_code, r.json()["code"]) == (422, "invalid_request")


def test_too_many_items(repo):
    with TestClient(create_app(Settings(refresh_on_start=False, max_estimate_items=1), repo)) as c:
        item = {"provider": "openai", "model": "gpt-4o", "usage": {"input_tokens": 1}}
        r = c.post("/v1/estimates", json={"items": [item, item]})
        assert (r.status_code, r.json()["code"]) == (422, "too_many_items")


def test_drift(client):
    body = client.get("/v1/drift").json()
    assert body["compared"]["litellm"] > 100 and body["compared"]["genai-prices"] > 100
    assert {d["kind"] for d in body["disagreements"]} <= {"different", "missing"}
    assert all(d["ours"] != d["theirs"] for d in body["disagreements"])


def test_drift_detects_a_changed_price():
    # The provider's own page raises a price; genai-prices hasn't caught up.
    repo = InMemoryRepository(Settings(refresh_on_start=False, litellm_url=""), collectors=[FakeCollector()])
    repo.load("genai-prices", fixture_bytes("genai-prices-v2.json"))
    repo.set_result("fake-openai", CollectResult(models=[primary_model("gpt-4o", input_mtok="3", output_mtok="10")]))
    with TestClient(create_app(Settings(refresh_on_start=False), repo)) as c:
        body = c.get("/v1/drift", params={"provider": "openai"}).json()
        hits = [d for d in body["disagreements"]
                if d["model"] == "gpt-4o" and d["source"] == "genai-prices" and d["kind"] == "different"]
        assert hits == [{"kind": "different", "provider": "openai", "model": "gpt-4o", "dimension": "input_tokens",
                         "price_key": "input_mtok", "above_input_tokens": None, "ours": "3", "source": "genai-prices",
                         "source_model": "gpt-4o", "theirs": "2.5"}]
        providers = {p["id"]: p for p in c.get("/v1/providers").json()["providers"]}
        assert providers["openai"]["sources"] == ["fake-openai"] and not providers["openai"]["fallback"]
        assert providers["anthropic"]["fallback"]


def test_not_ready_is_503_problem():
    with TestClient(create_app(Settings(refresh_on_start=False),
                               InMemoryRepository(Settings(refresh_on_start=False), collectors=[]))) as c:
        r = c.get("/v1/providers")
        assert (r.status_code, r.headers["content-type"], r.json()["code"]) == (503, PROBLEM, "not_ready")
        assert c.get("/readyz").status_code == 503
        assert c.get("/healthz").status_code == 200
        assert c.get("/v1/sources").status_code == 200


def test_sources_and_dimensions(client):
    sources = {s["id"]: s for s in client.get("/v1/sources").json()["sources"]}
    assert set(sources) == {"genai-prices", "litellm"}
    assert sources["genai-prices"]["role"] == "secondary"
    dims = {d["dimension"]: d for d in client.get("/v1/dimensions").json()["dimensions"]}
    assert dims["cache_read_tokens"]["per"] == 1000000 and dims["web_searches"]["per"] == 1000


def test_changes_feed():
    from datetime import UTC, datetime, timedelta

    from weathertop.catalog import Price, PriceEntry

    t0 = datetime(2026, 11, 16, 12, tzinfo=UTC)
    repo = InMemoryRepository(Settings(refresh_on_start=False, litellm_url=""), collectors=[FakeCollector()])
    gpt4o = primary_model("gpt-4o", input_mtok="2.5", output_mtok="10")
    old = primary_model("gpt-3.5-turbo", input_mtok="0.5", output_mtok="1.5")
    repo.set_result("fake-openai", CollectResult(models=[gpt4o, old]), t0)
    dearer = primary_model("gpt-4o", input_mtok="3", output_mtok="10")
    dearer.entries.append(PriceEntry(datetime(2027, 1, 1).date(), {"input_mtok": Price(Decimal("4"))}, "published",
                                     "fake-openai"))
    new = primary_model("gpt-5", input_mtok="1.25", output_mtok="10")
    repo.set_result("fake-openai", CollectResult(models=[dearer, new]), t0 + timedelta(days=1))
    with TestClient(create_app(Settings(refresh_on_start=False), repo)) as c:
        body = c.get("/v1/changes").json()
        kinds = [(ch["kind"], ch["model"], ch["effective_from"]) for ch in body["changes"]]
        assert kinds == [("model_added", "gpt-5", "2026-11-17"), ("model_removed", "gpt-3.5-turbo", "2026-11-17"),
                         ("price_changed", "gpt-4o", "2026-11-17"), ("scheduled_added", "gpt-4o", "2027-01-01")]
        assert body["next_after"] is None
        changed = body["changes"][2]
        inp = lambda card: next(p["price"] for p in card["prices"] if p["dimension"] == "input_tokens")  # noqa: E731
        assert (inp(changed["before"]), inp(changed["after"])) == ("2.5", "3")
        assert body["changes"][0]["before"] is None
        assert inp(body["changes"][1]["before"]) == "0.5" and body["changes"][1]["after"] is None

        page = c.get("/v1/changes", params={"limit": 2}).json()
        assert [ch["id"] for ch in page["changes"]] == [1, 2] and page["next_after"] == 2
        rest = c.get("/v1/changes", params={"after": 2}).json()
        assert [ch["id"] for ch in rest["changes"]] == [3, 4]
        only = c.get("/v1/changes", params=[("kind", "model_removed"), ("kind", "model_added")]).json()
        assert [ch["kind"] for ch in only["changes"]] == ["model_added", "model_removed"]
        assert c.get("/v1/changes", params={"provider": "openai", "model": "gpt-4o"}).json()["changes"][0][
            "kind"] == "price_changed"
        assert c.get("/v1/changes", params={"since": "2026-11-18"}).json()["changes"] == []
        assert c.get("/v1/changes", params={"kind": "nope"}).json()["code"] == "invalid_request"
        assert c.get("/v1/changes", params={"model": "gpt-4o"}).status_code == 422
        store = c.get("/v1/sources").json()["store"]
        assert (store["backend"], store["snapshots"], store["changes"]) == ("memory", 2, 4)



def test_scheduled_prices(client):
    body = client.get("/v1/scheduled").json()
    flash = [s for s in body["scheduled"] if s["model"] == "gemini-3.7-flash"]
    assert flash and flash[0]["effective_from"] == "2027-01-01"
    assert flash[0]["after"]["status"] == "scheduled" and flash[0]["before"]["status"] == "current"
    days = [s["effective_from"] for s in body["scheduled"]]
    assert days == sorted(days)
    assert all(s["provider"] == "google" for s in client.get("/v1/scheduled", params={"provider": "google"}).json()[
        "scheduled"])


def test_changes_newest_first():
    from datetime import UTC, datetime, timedelta

    t0 = datetime(2026, 11, 16, 12, tzinfo=UTC)
    repo = InMemoryRepository(Settings(refresh_on_start=False, litellm_url=""), collectors=[FakeCollector()])
    for day, price in enumerate(["1", "2", "3", "4"]):
        repo.set_result("fake-openai", CollectResult(models=[primary_model("gpt-4o", input_mtok=price)]),
                        t0 + timedelta(days=day))
    with TestClient(create_app(Settings(refresh_on_start=False), repo)) as c:
        page = c.get("/v1/changes", params={"order": "desc", "limit": 2}).json()
        assert [ch["id"] for ch in page["changes"]] == [3, 2]
        assert (page["next_before"], page["next_after"]) == (2, None)
        rest = c.get("/v1/changes", params={"order": "desc", "before": 2}).json()
        assert [ch["id"] for ch in rest["changes"]] == [1] and rest["next_before"] is None


def test_docs_redirect_to_the_portal_reference(client):
    r = client.get("/docs", follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (308, "/learn/reference")
