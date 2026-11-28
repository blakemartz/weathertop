"""xAI's docs models and pricing pages -> models: prices verbatim from the fixtures, tiers, variants, drift guard."""

import asyncio
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from weathertop import pricing
from weathertop import primary_xai as px
from weathertop.catalog import Price, Tier
from weathertop.collector import CollectError

FIXTURES = Path(__file__).parent / "fixtures" / "primary" / "xai"
MODELS = (FIXTURES / "models.md").read_bytes()
PRICING = (FIXTURES / "pricing.md").read_bytes()
DAY = date(2026, 11, 28)

D = Decimal
TEXT = {"grok-4.7", "grok-4.6", "grok-4.5", "grok-4.3", "grok-4.20-0309-reasoning", "grok-4.20-0309-non-reasoning",
        "grok-4.20-multi-agent-0309"}


@pytest.fixture(scope="module")
def result():
    return px.parse(MODELS, PRICING)


@pytest.fixture(scope="module")
def models(result):
    return {m.id: m for m in result.models}


def _long(base, long):
    return Price(D(base), (Tier(199_999, D(long)),))


def _variant(model, when):
    return next(v.prices for v in model.variants if v.when == when)


def test_every_model_on_the_page(models):
    assert set(models) == TEXT | {"grok-voice-3.0", "grok-voice-2.0"}
    for m in models.values():
        assert m.provider_id == "xai" and m.source == "xai-docs" and m.source_url == px.MODELS_URL
        assert len(m.entries) == 1 and m.entries[0].start_date is None and m.entries[0].basis == "unknown"
        assert m.aliases == []  # the page's alias rule names no concrete aliases
    assert models["grok-4.7"].context_window == 500_000
    assert models["grok-4.3"].context_window == 1_000_000


def test_text_prices_with_long_context_tiers(models):
    prices = models["grok-4.7"].entries[0].prices
    assert prices["input_mtok"] == _long("2.00", "4.00")
    assert prices["cache_read_mtok"] == _long("0.50", "1.00")
    assert prices["output_mtok"] == _long("6.00", "12.00")
    assert str(prices["input_mtok"].base) == "2.00"  # kept as written
    assert models["grok-4.5"].entries[0].prices["cache_read_mtok"] == _long("0.30", "0.60")
    assert models["grok-4.20-multi-agent-0309"].entries[0].prices["output_mtok"] == _long("2.50", "5.00")


def test_reaching_the_threshold_bills_the_whole_request_at_the_higher_rate(models):
    """'≥ 200k prompt tokens': a 200,000-token prompt is long context, a 199,999-token one isn't."""
    grok = models["grok-4.7"]
    at = pricing.estimate(grok, DAY, {"input_tokens": 200_000, "output_tokens": 1_000_000})
    assert at.total == D("0.2") * 4 + 12
    below = pricing.estimate(grok, DAY, {"input_tokens": 199_999, "output_tokens": 1_000_000})
    assert below.total == D("0.199999") * 2 + 6


def test_tool_prices_on_every_text_model(models):
    for model_id in TEXT:
        prices = models[model_id].entries[0].prices
        assert prices["web_searches_kcount"] == Price(D("5"))
        assert prices["code_executions_kcount"] == Price(D("5"))
    assert "web_searches_kcount" not in models["grok-voice-3.0"].entries[0].prices


def test_batch_is_20_percent_off_every_token_type(models):
    batch = _variant(models["grok-4.7"], px.BATCH)
    assert batch == {
        "input_mtok": _long("1.6", "3.2"), "cache_read_mtok": _long("0.4", "0.8"), "output_mtok": _long("4.8", "9.6"),
    }
    for model_id in TEXT:
        assert px.BATCH in [v.when for v in models[model_id].variants]


def test_priority_is_twice_standard(models):
    priority = _variant(models["grok-4.3"], px.PRIORITY)
    assert priority["input_mtok"] == _long("2.5", "5")
    assert priority["cache_read_mtok"] == _long("0.4", "0.8")
    assert any('"service_tier": "priority"' in n for n in models["grok-4.3"].notes)


def test_us_regional_endpoint_for_the_models_it_names(models, result):
    regional = _variant(models["grok-4.7"], px.REGIONAL)
    # the page's own figures: $2.20 / $0.55 / $6.60 below 200k, $4.40 / $1.10 / $13.20 from 200k
    assert regional == {
        "input_mtok": _long("2.2", "4.4"), "cache_read_mtok": _long("0.55", "1.1"),
        "output_mtok": _long("6.6", "13.2"),
    }
    assert px.REGIONAL in [v.when for v in models["grok-4.6"].variants]
    assert px.REGIONAL not in [v.when for v in models["grok-4.5"].variants]
    assert not any("regional example" in w for w in result.warnings)


def test_voice_models(models):
    voice = models["grok-voice-3.0"]
    assert voice.entries[0].prices == {"audio_hours": Price(D("4.80")), "input_text_messages_kcount": Price(D("4"))}
    assert not voice.deprecated and voice.variants == []
    assert models["grok-voice-2.0"].deprecated
    cost = pricing.estimate(voice, DAY, {"audio_seconds": 60, "input_text_messages": 1})
    assert cost.total == D("0.084")  # $0.08 a minute plus $0.004 a text input


def test_notes_and_warnings(result, models):
    assert any("Grok 4.7 Fast" in n and "not available on the public xAI API" in n for n in models["grok-4.7"].notes)
    assert not any("Fast" in n for n in models["grok-4.6"].notes)
    w = "\n".join(result.warnings)
    for unrepresented in ("grok-imagine-image-2.0: $0.04 / image", "grok-imagine-video-1.5: $0.080 / sec",
                          "Speech to Text", "Text to Speech", "X Search", "File Attachments", "Collections Search",
                          "'Files and Collections Pricing'", "'Download Costs'", "'Usage Guidelines Violation Fee'"):
        assert unrepresented in w, unrepresented
    assert "differently" not in w  # the pricing page's table agrees with the models page's


def test_collector_reads_both_pages():
    async def fetch(url):
        return {px.MODELS_URL: MODELS, px.PRICING_URL: PRICING}[url]

    out = asyncio.run(px.XaiDocsCollector().collect(fetch))
    assert len(out.models) >= px.XaiDocsCollector.min_models


def test_pricing_page_disagreeing_with_the_models_page_warns():
    changed = PRICING.replace(b"| grok-4.3 (< 200k prompt tokens) | 1M | $1.25 |",
                              b"| grok-4.3 (< 200k prompt tokens) | 1M | $1.50 |")
    assert changed != PRICING
    result = px.parse(MODELS, changed)
    assert any("prices grok-4.3 differently" in w for w in result.warnings)
    assert {m.id: m for m in result.models}["grok-4.3"].entries[0].prices["input_mtok"].base == D("1.25")


@pytest.mark.parametrize(("old", "new"), [
    (b"| Model | Context | Input / 1M tokens |", b"| Model | Context | Prompt / 1M tokens |"),  # a renamed column
    (b"### Text API Pricing", b"### Token prices"),  # the table's heading
    (b"| grok-4.7 (< 200k prompt tokens) | 500k | $2.00 |", b"| grok-4.7 (< 200k prompt tokens) | 500k | 2 USD |"),
    (b"| grok-4.7 (\xe2\x89\xa5 200k prompt tokens)", b"| grok-4.7 (\xe2\x89\xa5 300k prompt tokens)"),  # unpaired tier
    (b"grok-4.7 (< 200k prompt tokens)", b"grok-4.7 (short prompts)"),  # an unknown row qualifier
    (b"requests whose prompt reaches the listed token threshold", b"requests whose prompt passes a threshold"),
    (b"| Mode | Cost |", b"| Mode | Price |"),
])
def test_unknown_layout_raises(old, new):
    assert old in MODELS
    with pytest.raises(CollectError):
        px.parse(MODELS.replace(old, new, 1), PRICING)


def test_missing_optional_sections_warn():
    pricing_page = PRICING.replace(b"## Batch API Pricing", b"## Batch API").replace(
        b"## Priority Processing Pricing", b"## Priority")
    result = px.parse(MODELS, pricing_page)
    assert any("Batch API Pricing" in w for w in result.warnings)
    assert any("priority" in w for w in result.warnings)
    grok = {m.id: m for m in result.models}["grok-4.7"]
    assert [v.when for v in grok.variants] == [px.REGIONAL]
