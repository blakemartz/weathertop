"""Anthropic's docs pricing page -> models: prices verbatim from the fixture, derived variants, ids, drift guard."""

import asyncio
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from weathertop import primary_anthropic as pa
from weathertop.catalog import Price, Tier
from weathertop.collector import CollectError

FIXTURES = Path(__file__).parent / "fixtures" / "primary" / "anthropic"
PRICING = (FIXTURES / "pricing.md").read_bytes()
DEPRECATIONS = (FIXTURES / "model-deprecations.md").read_bytes()
TODAY = date(2026, 11, 16)

D = Decimal


@pytest.fixture(scope="module")
def result():
    return pa.parse(PRICING, DEPRECATIONS, today=TODAY)


@pytest.fixture(scope="module")
def models(result):
    return {m.id: m for m in result.models}


def _bases(prices):
    return {k: p.base for k, p in prices.items()}


def _variant(model, when):
    return next(v.prices for v in model.variants if v.when == when)


def test_every_model_on_the_page(models):
    assert len(models) == 21
    assert {"claude-fable-5-2", "claude-mythos-5-2", "claude-opus-5-5", "claude-opus-4-6", "claude-opus-4",
            "claude-sonnet-5", "claude-haiku-5-5", "claude-haiku-4-5"} <= set(models)
    for m in models.values():
        assert m.provider_id == "anthropic" and m.source == "anthropic-docs" and m.source_url == pa.PRICING_URL
        assert len(m.entries) == 1 and m.entries[0].start_date is None and m.entries[0].basis == "unknown"
        assert m.match is None and m.description is None and m.price_comments is None


def test_standard_prices(models):
    opus = models["claude-opus-4-6"]
    assert opus.name == "Claude Opus 4.6"
    assert _bases(opus.entries[0].prices) == {
        "input_mtok": D("5"), "cache_write_mtok": D("6.25"), "cache_write_1h_mtok": D("10"),
        "cache_read_mtok": D("0.50"), "output_mtok": D("25"), "web_searches_kcount": D("10"),
    }
    assert _bases(models["claude-opus-5-5"].entries[0].prices)["cache_read_mtok"] == D("0.20")
    assert _bases(models["claude-opus-4-1"].entries[0].prices)["output_mtok"] == D("75")


def test_long_prompt_tier(models):
    prices = models["claude-haiku-5-5"].entries[0].prices
    assert prices["input_mtok"] == Price(D("0.10"), (Tier(100_000, D("0.50")),))
    assert prices["output_mtok"] == Price(D("0.50"), (Tier(100_000, D("2.50")),))
    assert prices["cache_write_1h_mtok"] == Price(D("0.20"), (Tier(100_000, D("1")),))
    batch = _variant(models["claude-haiku-5-5"], pa.BATCH)
    assert batch["input_mtok"] == Price(D("0.05"), (Tier(100_000, D("0.25")),))
    assert batch["cache_read_mtok"] == Price(D("0.005"), (Tier(100_000, D("0.025")),))


def test_batch_prices_with_stacked_cache_multipliers(models):
    batch = _variant(models["claude-opus-4-6"], pa.BATCH)
    assert _bases(batch) == {
        "input_mtok": D("2.50"), "output_mtok": D("12.50"),
        "cache_write_mtok": D("3.125"), "cache_write_1h_mtok": D("5"), "cache_read_mtok": D("0.25"),
    }


def test_fast_mode(models):
    assert _bases(_variant(models["claude-fable-5-2"], pa.FAST))["input_mtok"] == D("16")
    assert _bases(_variant(models["claude-fable-5-2"], pa.FAST))["output_mtok"] == D("80")
    # one row "Claude Opus 5 / Claude Opus 4.8" prices both
    for model_id in ("claude-opus-5", "claude-opus-4-8"):
        fast = _bases(_variant(models[model_id], pa.FAST))
        assert fast["input_mtok"] == D("10") and fast["output_mtok"] == D("50")
        assert fast["cache_write_mtok"] == D("12.5")  # 1.25x the fast input price
    assert pa.FAST not in [v.when for v in models["claude-opus-4-6"].variants]
    assert any("research preview" in n for n in models["claude-opus-5"].notes)


def test_us_only_inference_is_a_regional_variant(models):
    opus = models["claude-opus-4-6"]
    regional = _bases(_variant(opus, pa.REGIONAL))
    assert regional == {
        "input_mtok": D("5.5"), "cache_write_mtok": D("6.875"), "cache_write_1h_mtok": D("11"),
        "cache_read_mtok": D("0.55"), "output_mtok": D("27.5"),
    }
    haiku = _variant(models["claude-haiku-5-5"], pa.REGIONAL)
    assert haiku["input_mtok"] == Price(D("0.11"), (Tier(100_000, D("0.55")),))
    # Claude 4.6 and later only
    for model_id in ("claude-opus-4-5", "claude-sonnet-4-5", "claude-haiku-4-5", "claude-opus-4-1"):
        assert pa.REGIONAL not in [v.when for v in models[model_id].variants]


def test_variants_stack(models):
    opus = models["claude-opus-4-8"]
    day = date(2026, 11, 16)
    assert opus.prices_at(day, {"processing": "batch", "region": "regional"})["input_mtok"].base == D("2.75")
    assert opus.prices_at(day, {"speed": "fast", "region": "regional"})["output_mtok"].base == D("55")
    assert opus.prices_at(day, {"processing": "batch"})["input_mtok"].base == D("2.50")
    assert opus.prices_at(day, {"region": "regional"})["input_mtok"].base == D("5.5")


def test_ids_aliases_and_deprecations(models):
    assert models["claude-opus-4-5"].aliases == ["claude-opus-4-5-20251101"]
    assert models["claude-opus-4-6"].aliases == []
    assert "claude-opus-4-5" in models["claude-opus-4-5"].names()
    opus41 = models["claude-opus-4-1"]
    assert opus41.aliases == ["claude-opus-4-1-20250805"]
    assert opus41.deprecated and opus41.retires_on == date(2026, 8, 5)
    assert any("retired, except on" in n for n in opus41.notes)
    sonnet45 = models["claude-sonnet-4-5"]
    assert sonnet45.deprecated and sonnet45.retires_on == date(2026, 11, 30)
    active = models["claude-opus-5-5"]
    assert not active.deprecated and active.retires_on is None
    assert "Retirement not sooner than September 22, 2027" in active.notes


def test_notes_and_warnings(result, models):
    assert any("is now the standard price" in n for n in models["claude-sonnet-5"].notes)
    assert not any("is now the standard price" in n for n in models["claude-sonnet-5-5"].notes)
    assert any("0.025x" in n for n in models["claude-fable-5-2"].notes)
    assert "limited availability" in models["claude-mythos-5-2"].notes
    assert any("Session runtime" in w for w in result.warnings)
    assert not any("upcoming date" in w for w in result.warnings)


def test_footnote_with_an_upcoming_date_warns():
    early = pa.parse(PRICING, DEPRECATIONS, today=date(2026, 8, 1))
    assert any("upcoming date" in w and "Claude Sonnet 5" in w for w in early.warnings)


def test_api_id_for():
    ids = ["claude-opus-4-6", "claude-opus-4-20250514", "claude-opus-4-1-20250805", "claude-3-5-haiku-20241022"]
    assert pa.api_id_for("Claude Opus 4.6", ids) == ("claude-opus-4-6", None)
    assert pa.api_id_for("Claude Opus 4", ids) == ("claude-opus-4", "claude-opus-4-20250514")
    assert pa.api_id_for("Claude Opus 4.1", ids) == ("claude-opus-4-1", "claude-opus-4-1-20250805")
    assert pa.api_id_for("Claude Haiku 3.5", ids) == ("claude-3-5-haiku", "claude-3-5-haiku-20241022")
    assert pa.api_id_for("Claude Opus 9", ids) == ("claude-opus-9", None)


def test_unknown_column_fails_loudly():
    changed = PRICING.replace(b"| Cache hits and refreshes |", b"| Cache hits (24h)         |", 1)
    with pytest.raises(CollectError, match="columns changed"):
        pa.parse(changed, DEPRECATIONS)


def test_missing_table_fails_loudly():
    with pytest.raises(CollectError, match="Batch processing"):
        pa.parse(PRICING.replace(b"### Batch processing", b"### Bulk processing"), DEPRECATIONS)
    with pytest.raises(CollectError, match="API model name"):
        pa.parse(PRICING, DEPRECATIONS.replace(b"API model name", b"Model"))


def test_unreadable_price_fails_loudly():
    with pytest.raises(CollectError, match="can't read price"):
        pa.parse(PRICING.replace(b"| $25 / MTok             |", b"| contact us             |", 1), DEPRECATIONS)


def test_older_layout_june_2026():
    old = pa.parse((FIXTURES / "pricing-2026-06-11.md").read_bytes(), DEPRECATIONS, today=TODAY)
    models = {m.id: m for m in old.models}
    assert len(models) == 13
    assert _bases(_variant(models["claude-opus-4-6"], pa.FAST)) == {
        "input_mtok": D("30"), "output_mtok": D("150"),
        "cache_write_mtok": D("37.5"), "cache_write_1h_mtok": D("60"), "cache_read_mtok": D("3"),
    }
    haiku35 = models["claude-3-5-haiku"]
    assert haiku35.aliases == ["claude-3-5-haiku-20241022"]
    assert _bases(haiku35.entries[0].prices)["input_mtok"] == D("0.80")
    assert _bases(_variant(models["claude-sonnet-4-6"], pa.REGIONAL))["input_mtok"] == D("3.3")
    assert pa.REGIONAL not in [v.when for v in models["claude-opus-4-5"].variants]


def test_collect_fetches_both_pages():
    pages = {pa.PRICING_URL: PRICING, pa.DEPRECATIONS_URL: DEPRECATIONS}
    fetched = []

    async def fetch(url: str) -> bytes:
        fetched.append(url)
        return pages[url]

    collector = pa.AnthropicDocsCollector()
    result = asyncio.run(collector.collect(fetch))
    assert sorted(fetched) == sorted(collector.urls)
    assert collector.id == "anthropic-docs" and collector.provider_id == "anthropic"
    assert len(result.models) >= collector.min_models
