"""Every primary collector on its fixtures, through the repository and the API (no network)."""

import asyncio
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from weathertop import primary_anthropic as pa
from weathertop import primary_copilot as pc
from weathertop import primary_devin as pdv
from weathertop import primary_google as pg
from weathertop import primary_openai as po
from weathertop import primary_tavily as ptv
from weathertop import primary_typesafe as pt
from weathertop import primary_xai as px
from weathertop.api import create_app
from weathertop.repo import InMemoryRepository, discover_collectors
from weathertop.settings import Settings

from .conftest import fixture_bytes

P = Path(__file__).parent / "fixtures" / "primary"
FILES = {
    pa.PRICING_URL: "anthropic/pricing.md",
    pa.DEPRECATIONS_URL: "anthropic/model-deprecations.md",
    po.PRICING_URL: "openai/pricing.md",
    po.DEPRECATIONS_URL: "openai/deprecations.md",
    pg.GEMINI_API_MD_URL: "google/gemini-api-pricing-2026-10-04.md",
    pg.GEMINI_API_HTML_URL: "google/gemini-api-pricing-2026-11-02.html",
    pg.VERTEX_URL: "google/vertex-pricing-2026-11-16.html",
    pg.VERTEX_PARTNER_URL: "google/vertex-partner-pricing-2026-11-16.html",
    pc.PRICING_URL: "copilot/copilot__models-and-pricing.yml",
    pc.IMAGE_URL: "copilot/copilot__image-models-and-pricing.yml",
    pc.DEPRECATIONS_URL: "copilot/copilot__model-deprecation-history.yml",
    pc.RELEASE_URL: "copilot/copilot__model-release-status.yml",
    pc.VARIABLES_URL: "copilot/variables__copilot.yml",
    pc.PRODUCT_URL: "copilot/variables__product.yml",
    pc.PAGE_URL: "copilot/copilot-billing__models-and-pricing.md",
    pdv.MODELS_URL: "devin/models.html",
    px.MODELS_URL: "xai/models.md",
    px.PRICING_URL: "xai/pricing.md",
    pt.MODELS_URL: "typesafe/models.md",
    ptv.CREDITS_URL: "tavily/api-credits.md",
}
D = Decimal


async def fetch(url: str) -> bytes:
    return (P / FILES[url]).read_bytes()


def test_discovery_finds_every_collector():
    assert {c.id for c in discover_collectors()} == {
        "anthropic-docs", "openai-docs", "gemini-api-docs", "vertex-docs", "github-docs-copilot", "devin-docs",
        "xai-docs", "typesafe-docs", "tavily-docs"}


@pytest.fixture(scope="module")
def primary():
    collectors = [pa.AnthropicDocsCollector(), po.OpenAIDocsCollector(), pg.GeminiApiCollector(),
                  pg.VertexCollector(), pc.CopilotCollector(history=False), pdv.DevinCollector(),
                  px.XaiDocsCollector(), pt.TypeSafeDocsCollector(), ptv.TavilyDocsCollector()]
    repo = InMemoryRepository(Settings(refresh_on_start=False), collectors=collectors)
    repo.load("genai-prices", fixture_bytes("genai-prices-v2.json"))
    repo.load("litellm", fixture_bytes("litellm.json"))
    for c in collectors:
        repo.set_result(c.id, asyncio.run(c.collect(fetch)))
    with TestClient(create_app(Settings(refresh_on_start=False), repo)) as client:
        yield client


def test_every_provider_served_from_its_own_source(primary):
    providers = {p["id"]: p for p in primary.get("/v1/providers").json()["providers"]}
    assert set(providers) == {"openai", "anthropic", "google", "google-vertex", "github-copilot", "devin", "xai",
                              "typesafe", "tavily"}
    assert not any(p["fallback"] for p in providers.values())
    assert providers["google-vertex"]["sources"] == ["vertex-docs"]


def test_claude_on_vertex_vs_anthropic_api(primary):
    def card(provider, model):
        r = primary.get("/v1/rates", params={"provider": provider, "model": model})
        assert r.status_code == 200, r.json()
        return r.json()["rates"][0]

    vertex = card("google-vertex", "publishers/anthropic/models/claude-opus-4-6@20260301")
    api = card("anthropic", "claude-opus-4-6")
    assert vertex["model"] == api["model"] == "claude-opus-4-6"
    assert vertex["source"] == "vertex-docs" and api["source"] == "anthropic-docs"
    regional = [v for v in vertex["version"]["variants"] if v["when"] == {"region": "regional"}]
    assert regional, "Vertex non-global endpoints are priced as a regional variant"


def test_estimate_across_primary_providers(primary):
    devin_model = primary.get("/v1/providers/devin/models").json()["models"][0]["id"]
    items = [
        {"id": "vertex", "provider": "google-vertex", "model": "claude-opus-4-6",
         "usage": {"input_tokens": 1_000_000}, "price_context": {"region": "regional"}},
        {"id": "devin-ent", "provider": "devin", "model": devin_model,
         "usage": {"input_tokens": 1_000_000}, "price_context": {"plan": "enterprise"}},
        {"id": "copilot", "provider": "github-copilot", "model": "gpt-5.4-nano", "usage": {"input_tokens": 1_000_000}},
        {"id": "grok-long", "provider": "xai", "model": "grok-4.7",
         "usage": {"input_tokens": 200_000, "output_tokens": 1_000_000}},
        {"id": "grok-batch", "provider": "xai", "model": "grok-4.7", "usage": {"input_tokens": 100_000},
         "price_context": {"processing": "batch"}},
        {"id": "jev", "provider": "typesafe", "model": "jev-latest",
         "usage": {"input_tokens": 1_000_000_000, "output_tokens": 1_000_000}},
        {"id": "tavily", "provider": "tavily", "model": "credits", "usage": {"credits": 125}},
    ]
    out = {i["id"]: i for i in primary.post("/v1/estimates", json={"items": items}).json()["items"]}
    assert all(i["error"] is None for i in out.values()), out
    assert D(out["copilot"]["total"]) == D("0.20")
    # a 200k-token prompt reaches xAI's long-context threshold: the whole request at the higher rate
    assert D(out["grok-long"]["total"]) == D("0.2") * 4 + 12
    assert D(out["grok-batch"]["total"]) == D("0.16")  # 20% off $2.00
    assert D(out["jev"]["total"]) == D("42")  # $42 per billion input tokens; output is free
    assert D(out["tavily"]["total"]) == D("1")  # 125 credits at $0.008
    api_opus = primary.get("/v1/rates", params={"provider": "anthropic", "model": "claude-opus-4-6"}).json()
    base = next(p for p in api_opus["rates"][0]["version"]["prices"] if p["dimension"] == "input_tokens")["price"]
    assert D(out["vertex"]["total"]) == D(base) * D("1.1")  # regional = global + 10% on Vertex


def test_plans_are_not_served(primary):
    """Only per-unit list prices are served: there are no subscription or seat plans."""
    assert primary.get("/v1/plans").status_code == 404
    assert not any("plans" in p for p in primary.get("/v1/providers").json()["providers"])


def test_history_is_labelled_by_basis(primary):
    versions = primary.get("/v1/providers/anthropic/models/claude-opus-4-6/history").json()["versions"]
    assert versions[-1]["source"] == "anthropic-docs"
    assert {v["basis"] for v in versions} <= {"published", "observed", "secondary", "unknown"}
    assert any(v["source"] == "genai-prices" for v in versions[:-1])  # older history from the secondary


def test_drift_and_source_warnings(primary):
    body = primary.get("/v1/drift").json()
    assert body["compared"]["genai-prices"] > 300
    assert body["source_warnings"]["vertex-docs"]  # the partner page's own inconsistencies


def test_every_primary_result_survives_a_restart_through_the_store(tmp_path):
    url = f"sqlite:///{tmp_path / 'weathertop.sqlite'}"
    collectors = [pa.AnthropicDocsCollector(), po.OpenAIDocsCollector(), pg.GeminiApiCollector(),
                  pg.VertexCollector(), pc.CopilotCollector(history=False), pdv.DevinCollector(),
                  px.XaiDocsCollector(), pt.TypeSafeDocsCollector(), ptv.TavilyDocsCollector()]

    def repo():
        r = InMemoryRepository(Settings(refresh_on_start=False, litellm_url="", database_url=url),
                               collectors=collectors)
        r.sync_store()
        return r

    first = repo()
    first.load("genai-prices", fixture_bytes("genai-prices-v2.json"))
    for c in collectors:
        first.set_result(c.id, asyncio.run(c.collect(fetch)))
    again = repo()
    assert again.ready() and again.store_status().snapshots == 10
    for p in first.providers():
        q = again.provider(p.id)
        assert [m.id for m in q.models] == [m.id for m in p.models]
        for m in p.models:
            assert q.model_by_id(m.id).versions() == m.versions(), (p.id, m.id)
