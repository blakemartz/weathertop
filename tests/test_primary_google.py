"""Google collectors (primary_google.py) on fixtures: Gemini API (markdown + HTML), Vertex Google and Claude models."""

import asyncio
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from weathertop.catalog import Model, Price, Tier, canonical_ref
from weathertop.collector import CollectError
from weathertop.primary_google import (
    GEMINI_API_HTML_URL,
    GEMINI_API_MD_URL,
    VERTEX_PARTNER_URL,
    VERTEX_URL,
    GeminiApiCollector,
    VertexCollector,
    claude_id,
    parse_gemini_api,
    parse_vertex_google,
    parse_vertex_partner,
)

FIXTURES = Path(__file__).parent / "fixtures" / "primary" / "google"
TODAY = date(2026, 11, 16)
BATCH = {"processing": "batch"}
REGIONAL = {"region": "regional"}


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def by_id(models: list[Model]) -> dict[str, Model]:
    return {m.id: m for m in models}


def D(s: str) -> Decimal:
    return Decimal(s)


@pytest.fixture(scope="module")
def gemini_md():
    return parse_gemini_api(fixture("gemini-api-pricing-2026-10-04.md"))


@pytest.fixture(scope="module")
def gemini_html():
    return parse_gemini_api(fixture("gemini-api-pricing-2026-11-02.html"), GEMINI_API_HTML_URL)


@pytest.fixture(scope="module")
def vertex():
    return parse_vertex_google(fixture("vertex-pricing-2026-11-16.html"))


@pytest.fixture(scope="module")
def claude():
    return parse_vertex_partner(fixture("vertex-partner-pricing-2026-11-16.html"))


# ---- Gemini Developer API --------------------------------------------------------------------------------


def test_gemini_tiered_price_and_variants(gemini_md):
    m = by_id(gemini_md.models)["gemini-3.1-pro-preview"]
    assert m.provider_id == "google" and m.source == "gemini-api-docs" and m.source_url == GEMINI_API_MD_URL
    # "$2.00, prompts <= 200k tokens $4.00, prompts > 200k tokens"
    std = m.prices_at(TODAY)
    assert std["input_mtok"] == Price(D("2.00"), (Tier(200_000, D("4.00")),))
    assert std["output_mtok"] == Price(D("12.00"), (Tier(200_000, D("18.00")),))
    assert std["cache_read_mtok"] == Price(D("0.20"), (Tier(200_000, D("0.40")),))
    # "$4.50 / 1,000,000 tokens per hour (storage price)"
    assert std["cache_storage_mtok_hours"] == Price(D("4.50"))
    assert m.prices_at(TODAY, BATCH)["input_mtok"] == Price(D("1.00"), (Tier(200_000, D("2.00")),))
    assert m.prices_at(TODAY, {"service_tier": "flex"})["output_mtok"].base == D("6.00")
    priority = m.prices_at(TODAY, {"service_tier": "priority"})
    assert priority["input_mtok"] == Price(D("3.60"), (Tier(200_000, D("7.20")),))
    assert std["input_mtok"].at(250_000) == (D("4.00"), Tier(200_000, D("4.00")))
    # the second id of the section gets the same card
    assert by_id(gemini_md.models)["gemini-3.1-pro-preview-customtools"].prices_at(TODAY) == std


def test_gemini_dated_future_price(gemini_md):
    m = by_id(gemini_md.models)["gemini-3.8-flash"]
    # "$0.75 through December 31, 2026. $1.50 starting January 1, 2027."
    assert [(e.start_date, e.basis) for e in m.entries] == [(None, "unknown"), (date(2027, 1, 1), "published")]
    assert m.prices_at(date(2026, 12, 31))["input_mtok"].base == D("0.75")
    assert m.prices_at(date(2027, 1, 1))["input_mtok"].base == D("1.50")
    assert m.prices_at(date(2027, 1, 1))["cache_storage_mtok_hours"].base == D("1.00")
    assert m.prices_at(date(2026, 12, 31))["cache_storage_mtok_hours"].base == D("0.50")
    # dated variants too: batch is 0.375 now, 0.75 from 2027
    assert m.prices_at(date(2026, 12, 31), BATCH)["input_mtok"].base == D("0.375")
    assert m.prices_at(date(2027, 1, 1), BATCH)["input_mtok"].base == D("0.75")
    assert m.prices_at(date(2027, 1, 1), {"service_tier": "priority"})["output_mtok"].base == D("13.50")
    statuses = [v.status(TODAY) for v in m.versions()]
    assert statuses == ["current", "scheduled"]


def test_gemini_grounding_audio_and_per_unit_prices(gemini_md):
    models = by_id(gemini_md.models)
    flash = models["gemini-3.8-flash"].prices_at(TODAY)
    assert flash["web_searches_kcount"] == Price(D("14"))  # "then $14 per 1,000 requests"
    assert any("5,000 free search requests per month" in n for n in models["gemini-3.8-flash"].notes)
    assert models["gemini-2.5-pro"].prices_at(TODAY)["web_searches_kcount"] == Price(D("35"))
    # "$0.25 (text / image / video) $0.50 (audio)"
    lite = models["gemini-3.1-flash-lite"].prices_at(TODAY)
    assert lite["input_mtok"].base == D("0.25") and lite["input_audio_mtok"].base == D("0.50")
    # "$0.75 (text) $3.00 or $0.005/min (audio) $1.00 or $0.002/min (image/video)"
    live = models["gemini-3.8-live"].prices_at(TODAY)
    assert (live["input_mtok"].base, live["input_audio_mtok"].base, live["input_image_mtok"].base) == (
        D("0.75"), D("3.00"), D("1.00"))
    assert live["output_audio_mtok"].base == D("12.00")
    # "$12.00 (text and thinking) $120.00 (images)"; "$0.0006 (image)" (per image) is a note, not a token price
    image = models["gemini-3-pro-image"]
    assert image.prices_at(TODAY)["output_image_mtok"].base == D("120.00")
    assert "input_image_mtok" not in image.prices_at(TODAY, BATCH)
    assert any("$0.0006" in n for n in image.notes)


def test_gemini_deprecation_and_counts(gemini_md):
    models = by_id(gemini_md.models)
    assert len(gemini_md.models) >= GeminiApiCollector.min_models
    old = models["gemini-2.5-flash-image"]
    assert old.deprecated and old.retires_on == date(2026, 10, 2)
    assert any("per image" in n for n in old.notes)  # output priced per image only
    assert "veo-3.1-generate-preview" not in models  # per second, not per token
    assert any("not priced per token" in w for w in gemini_md.warnings)


def test_gemini_html_layout(gemini_html):
    models = by_id(gemini_html.models)
    argon = models["gemini-4-argon"]
    # "$2.00 through November 30, 2026.<br>$4.00 starting December 1, 2026."
    assert argon.prices_at(TODAY)["input_mtok"].base == D("2.00")
    assert argon.prices_at(date(2026, 12, 1))["input_mtok"].base == D("4.00")
    assert argon.entries[1].start_date == date(2026, 12, 1) and argon.entries[1].basis == "published"
    assert models["gemini-3.1-pro-preview"].prices_at(TODAY)["input_mtok"] == Price(
        D("2.00"), (Tier(200_000, D("4.00")),))
    assert any(w.startswith("Gemini API: skipped tiers") and "Contributor" in w for w in gemini_html.warnings)


@pytest.fixture(scope="module")
def gemini_markdoc():
    return parse_gemini_api(fixture("gemini-api-pricing-2026-11-16.md"))


def test_gemini_markdoc_layout(gemini_markdoc):
    """aistudio.google.com's Markdoc page: tabs are the tiers, `{% table %}` items the cells."""
    models = by_id(gemini_markdoc.models)
    assert len(models) == 34
    assert {"gemini-4-carbon", "gemini-3.8-flash", "gemini-2.5-pro", "gemini-embedding-001"} <= set(models)
    # '$1.25, prompts <= 200k tokens / $2.50, prompts > 200k tokens': unescaped '<' and '>' survive cleaning
    assert models["gemini-2.5-pro"].prices_at(TODAY)["input_mtok"] == Price(D("1.25"), (Tier(200_000, D("2.50")),))
    assert models["gemini-3.1-pro-preview"].prices_at(TODAY)["output_mtok"].tiers
    assert models["gemini-2.5-flash"].prices_at(TODAY, BATCH)["input_mtok"].base < D("0.30")
    assert any("Contributor" in w for w in gemini_markdoc.warnings)


def test_gemini_markdoc_scheduled_change(gemini_markdoc):
    """'$2.00 through November 30, 2026. $4.00 starting December 1, 2026.': a published, scheduled version."""
    carbon = by_id(gemini_markdoc.models)["gemini-4-carbon"]
    assert [(v.effective_from, v.basis, v.status(TODAY)) for v in carbon.versions()] == [
        (None, "unknown", "current"), (date(2026, 12, 1), "published", "scheduled")]
    before, after = carbon.prices_at(date(2026, 11, 30)), carbon.prices_at(date(2026, 12, 1))
    assert (before["input_mtok"].base, before["output_mtok"].base) == (D("2.00"), D("10.00"))
    assert (after["input_mtok"].base, after["output_mtok"].base) == (D("4.00"), D("20.00"))
    assert carbon.prices_at(date(2026, 12, 1), BATCH)["input_mtok"].base == D("2.00")
    changing = {m.id for m in gemini_markdoc.models if any(e.basis == "published" for e in m.entries)}
    assert {"gemini-4-carbon", "gemini-4-argon", "gemini-3.8-flash", "gemini-3.6-flash"} <= changing


@pytest.fixture(scope="module")
def gemini_html_tables():
    return parse_gemini_api(fixture("gemini-api-pricing-2026-12-17.md"))


def test_gemini_markdown_with_html_tables(gemini_html_tables):
    """aistudio.google.com's markdown with raw HTML tables, each after a bare tier label ("Standard", "Batch")."""
    models = by_id(gemini_html_tables.models)
    assert len(models) == 39
    carbon = models["gemini-4-carbon"]
    assert carbon.name == "Gemini 4 Carbon"  # the heading's {#id} anchor is dropped
    assert carbon.prices_at(TODAY)["input_mtok"] == Price(D("4.00"))
    assert carbon.prices_at(TODAY, BATCH)["input_mtok"] == Price(D("2.00"))
    assert carbon.prices_at(TODAY, {"service_tier": "priority"})["input_mtok"] == Price(D("7.20"))
    assert models["gemini-3.5-flash-lite"].prices_at(TODAY)["cache_storage_mtok_hours"] == Price(D("1.00"))
    assert any(w.startswith("Gemini API: skipped tiers") and "Contributor" in w for w in gemini_html_tables.warnings)


def test_gemini_layout_change_raises():
    with pytest.raises(CollectError, match="Paid Tier"):
        parse_gemini_api(b"# Pricing\n\n## Gemini 9\n\n| a | b |\n|---|---|\n| 1 | 2 |\n")
    with pytest.raises(CollectError, match="no </table>"):
        parse_gemini_api(b"# Pricing\n\n## Gemini 9\n\nStandard\n\n<table>\n<tr>\n<th>\n\nPaid Tier\n")


# ---- Vertex: Google models ------------------------------------------------------------------------------


def test_vertex_global_regional_and_tabs(vertex):
    models = by_id(vertex.models)
    m = models["gemini-4-hydrogen"]
    assert m.provider_id == "google-vertex" and m.source == "vertex-docs" and m.source_url == VERTEX_URL
    assert m.prices_at(TODAY)["input_mtok"].base == D("1.50")  # Global
    assert m.prices_at(TODAY, REGIONAL)["input_mtok"].base == D("1.65")  # Non-global
    assert m.prices_at(TODAY, BATCH)["input_mtok"].base == D("0.75")
    assert m.prices_at(TODAY, {**BATCH, **REGIONAL})["input_mtok"].base == D("0.825")
    assert m.prices_at(TODAY, {"service_tier": "priority"})["output_mtok"].base == D("13.50")
    # output rows repeat the output price under the cache columns: not read as cache prices
    assert m.prices_at(TODAY)["cache_read_mtok"].base == D("0.075")
    # "*** Pricing for cache write effective January 12, 2027"
    assert "cache_write_mtok" not in m.prices_at(TODAY)
    assert m.prices_at(date(2027, 1, 12))["cache_write_mtok"].base == D("1.875")
    assert m.prices_at(date(2027, 1, 12), REGIONAL)["cache_write_mtok"].base == D("2.0625")
    # Gemini 3 "Flex/Batch" tab -> both variants; "Global (Batch)" / "Global (Flex)" region labels
    flash = models["gemini-3.5-flash"]
    assert flash.prices_at(TODAY, BATCH)["input_mtok"].base == D("0.75")
    assert flash.prices_at(TODAY, {"service_tier": "flex"})["input_mtok"].base == D("0.75")
    assert flash.prices_at(TODAY, {"service_tier": "flex", **REGIONAL})["input_mtok"].base == D("0.825")


def test_vertex_tiers_dates_and_storage(vertex):
    models = by_id(vertex.models)
    pro = models["gemini-3.1-pro-preview"].prices_at(TODAY)
    assert pro["input_mtok"] == Price(D("2.00"), (Tier(200_000, D("4.00")),))
    assert pro["cache_read_mtok"] == Price(D("0.20"), (Tier(200_000, D("0.40")),))
    # "Gemini 3.1 Pro | $0.0000045" per token-hour -> $4.5 per 1M token-hours
    assert pro["cache_storage_mtok_hours"] == Price(D("4.5"))
    # "Gemini 3.8 Flash* through December 31, 2026" / "Gemini 3.8 Flash Starting January 1, 2027"
    flash = models["gemini-3.8-flash"]
    assert flash.prices_at(TODAY)["input_mtok"].base == D("0.75")
    assert flash.prices_at(date(2027, 1, 1))["input_mtok"].base == D("1.50")
    assert flash.prices_at(date(2027, 1, 1), REGIONAL)["input_mtok"].base == D("1.65")
    assert flash.prices_at(TODAY)["cache_storage_mtok_hours"] == Price(D("1"))
    er = models["gemini-er-2.0"]  # storage "(through December 31, 2026)" $0.0000005 / "(Starting ...)" $0.000001
    assert er.prices_at(TODAY)["cache_storage_mtok_hours"].base == D("0.5")
    assert er.prices_at(date(2027, 1, 1))["cache_storage_mtok_hours"].base == D("1")
    # "Gemini 4 Carbon (Starting December 1, 2026), Gemini 4 Carbon Cyber Permissive"
    assert models["gemini-4-carbon"].prices_at(date(2026, 12, 1))["input_mtok"].base == D("4.00")
    assert models["gemini-4-carbon"].prices_at(TODAY)["input_mtok"].base == D("2.00")
    assert models["gemini-4-carbon-cyber-permissive"].prices_at(TODAY)["input_mtok"].base == D("4.00")
    # the "Input: video, image" row is its own modality, not the > 200K tier of the text input
    live = models["gemini-3.8-live"].prices_at(TODAY)
    assert live["input_mtok"] == Price(D("0.75")) and live["input_image_mtok"] == Price(D("1.00"))
    assert models["gemini-2.5-pro"].prices_at(TODAY)["web_searches_kcount"] == Price(D("35"))
    assert models["gemini-3.8-flash"].prices_at(TODAY)["web_searches_kcount"] == Price(D("14"))


def test_vertex_skips_and_guard(vertex):
    ids = {m.id for m in vertex.models}
    assert len(ids) >= 30 and all(re.match(r"gemini|gemma", i) for i in ids)
    assert any("Provisioned Throughput" in w for w in vertex.warnings)
    with pytest.raises(CollectError):
        parse_vertex_google(b"<html><body><h2>Something else</h2><table><tr><td>x</td></tr></table></body></html>")


# ---- Vertex: Claude ----------------------------------------------------------------------------------


def test_claude_on_vertex_prices(claude):
    models = by_id(claude.models)
    m = models["claude-opus-4-6"]
    assert m.provider_id == "google-vertex" and m.name == "Claude Opus 4.6" and m.source_url == VERTEX_PARTNER_URL
    std = m.prices_at(TODAY)
    assert {k: p.base for k, p in std.items()} == {
        "input_mtok": D("5.00"), "output_mtok": D("25.00"), "cache_write_mtok": D("6.25"),
        "cache_write_1h_mtok": D("10.00"), "cache_read_mtok": D("0.50"), "web_searches_kcount": D("10"),
    }
    assert m.prices_at(TODAY, REGIONAL)["cache_write_1h_mtok"].base == D("11.00")
    assert m.prices_at(TODAY, BATCH)["cache_write_1h_mtok"].base == D("5.00")
    assert m.prices_at(TODAY, {**BATCH, **REGIONAL})["input_mtok"].base == D("2.75")
    # long context: Sonnet 4.5 "=< 200K" / "> 200K", Haiku 5.5 "=< 100K" / "> 100K"
    sonnet = models["claude-sonnet-4-5"]
    assert sonnet.prices_at(TODAY)["cache_write_1h_mtok"] == Price(D("6.00"), (Tier(200_000, D("12.00")),))
    assert sonnet.prices_at(TODAY, REGIONAL)["input_mtok"] == Price(D("3.30"), (Tier(200_000, D("6.60")),))
    assert models["claude-haiku-5-5"].prices_at(TODAY)["input_mtok"] == Price(D("0.10"), (Tier(100_000, D("0.50")),))


def test_claude_page_errors_are_warnings(claude):
    w = "\n".join(claude.warnings)
    models = by_id(claude.models)
    # Opus 5.5 batch input $2.50 is not 50% of $4.00: kept as published, warned
    assert models["claude-opus-5-5"].prices_at(TODAY, BATCH)["input_mtok"].base == D("2.50")
    assert "claude-opus-5-5: batch input_mtok is $2.50" in w
    # Sonnet 4.5's duplicate conflicting "5m Batch Cache Write" rows: the first one wins
    assert models["claude-sonnet-4-5"].prices_at(TODAY, BATCH)["cache_write_mtok"].base == D("1.88")
    assert "Claude Sonnet 4.5: duplicate '5m Batch Cache Write' rows ($1.88 vs $1.00)" in w
    assert "unknown row type '5m Batch Write'" in w
    assert "xAI's Grok models" in w  # other partners skipped, listed once


def test_claude_ids_exist_at_anthropic(claude):
    known = {canonical_ref(i) for i in re.findall(r"claude-[a-z0-9-]+", fixture("anthropic-model-deprecations.md")
                                                   .decode())}
    ids = {m.id for m in claude.models}
    assert len(ids) >= 10
    assert ids <= known, ids - known
    assert claude_id("Sonnet 5.5") == "claude-sonnet-5-5"
    assert claude_id("Claude Sonnet 5") == "claude-sonnet-5"
    assert claude_id("Opus 4.6") == "claude-opus-4-6"


def test_claude_guard():
    with pytest.raises(CollectError, match="Anthropic"):
        parse_vertex_partner(b"<html><body><h2>xAI's Grok models</h2><table><tr><td>Model</td></tr></table></html>")


# ---- collect() -------------------------------------------------------------------------------------------


def fake_fetch(pages: dict[str, bytes | Exception]):
    calls: list[str] = []

    async def fetch(url: str) -> bytes:
        calls.append(url)
        page = pages[url]
        if isinstance(page, Exception):
            raise page
        return page

    return fetch, calls


def test_vertex_collect():
    fetch, calls = fake_fetch({VERTEX_URL: fixture("vertex-pricing-2026-11-16.html"),
                               VERTEX_PARTNER_URL: fixture("vertex-partner-pricing-2026-11-16.html")})
    result = asyncio.run(VertexCollector().collect(fetch))
    ids = [m.id for m in result.models]
    assert calls == [VERTEX_URL, VERTEX_PARTNER_URL]
    assert len(ids) == len(set(ids)) >= VertexCollector.min_models
    assert "gemini-3.1-pro-preview" in ids and "claude-opus-4-6" in ids
    assert all(m.provider_id == "google-vertex" and m.source == "vertex-docs" for m in result.models)
    assert result.warnings


def test_gemini_collect_markdown_then_html_fallback():
    fetch, calls = fake_fetch({GEMINI_API_MD_URL: fixture("gemini-api-pricing-2026-10-04.md")})
    result = asyncio.run(GeminiApiCollector().collect(fetch))
    assert calls == [GEMINI_API_MD_URL] and len(result.models) >= 15

    fetch, calls = fake_fetch({GEMINI_API_MD_URL: RuntimeError("404"),
                               GEMINI_API_HTML_URL: fixture("gemini-api-pricing-2026-11-02.html")})
    result = asyncio.run(GeminiApiCollector().collect(fetch))
    assert calls == [GEMINI_API_MD_URL, GEMINI_API_HTML_URL]
    assert result.models[0].source_url == GEMINI_API_HTML_URL


def test_gemini_collect_fails_when_neither_document_is_the_pricing_page():
    other = b"<html><head><title>Sign in</title></head><body><p>Continue to your account.</p></body></html>"
    fetch, calls = fake_fetch({GEMINI_API_MD_URL: other, GEMINI_API_HTML_URL: other})
    with pytest.raises(CollectError, match="Gemini API pricing"):
        asyncio.run(GeminiApiCollector().collect(fetch))
    assert calls == [GEMINI_API_MD_URL, GEMINI_API_HTML_URL]
