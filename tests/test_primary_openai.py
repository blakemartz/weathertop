"""OpenAI's docs pricing page -> models: prices verbatim from the fixture, tiers, variants, ids, drift guard."""

import asyncio
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from weathertop import primary_openai as po
from weathertop.catalog import Price, Tier
from weathertop.collector import CollectError

FIXTURES = Path(__file__).parent / "fixtures" / "primary" / "openai"
PRICING = (FIXTURES / "pricing.md").read_bytes()
DEPRECATIONS = (FIXTURES / "deprecations.md").read_bytes()

D = Decimal
BATCH = {"processing": "batch"}
FLEX = {"service_tier": "flex"}
FAST = {"service_tier": "fast"}
ULTRAFAST = {"service_tier": "ultrafast"}


@pytest.fixture(scope="module")
def result():
    return po.parse(PRICING, DEPRECATIONS)


@pytest.fixture(scope="module")
def models(result):
    return {m.id: m for m in result.models}


def _variant(model, when):
    return next(v.prices for v in model.variants if v.when == when)


def _long(base, long):
    return Price(D(base), (Tier(272_000, D(long)),))


def test_every_text_model_on_the_page(models):
    assert len(models) == 41
    assert {"gpt-6-astra", "gpt-6.1-sol", "gpt-5.5", "gpt-5.4-mini", "o3", "gpt-6-cyber", "gpt-6-astra-law",
            "text-embedding-3-small", "omni-moderation-latest"} <= set(models)
    # image, audio, transcription and fine-tuning models are skipped
    assert not {"gpt-image-2", "gpt-realtime", "gpt-live-1", "whisper", "gpt-4o-2024-08-06"} & set(models)
    for m in models.values():
        assert m.provider_id == "openai" and m.source == "openai-docs" and m.source_url == po.PRICING_URL
        assert m.entries[0].start_date is None and m.entries[0].basis == "unknown"


def test_wide_table_short_and_long_context(models):
    prices = models["gpt-6-astra"].entries[0].prices
    assert prices["input_mtok"] == _long("10.00", "20.00")
    assert prices["output_mtok"] == _long("50.00", "75.00")
    assert prices["cache_read_mtok"] == _long("1.00", "2.00")
    assert prices["cache_write_mtok"] == _long("12.50", "25.00")
    assert prices["cache_write_12h_mtok"] == _long("25.00", "50.00")
    # "gpt-5.5 (<272K context length)": the suffix is the short-context marker; no cache writes ("-")
    gpt55 = models["gpt-5.5"].entries[0].prices
    assert gpt55["input_mtok"] == _long("5.00", "10.00")
    assert "cache_write_mtok" not in gpt55


def test_narrow_table(models):
    prices = models["gpt-5.4-mini"].entries[0].prices
    assert prices["input_mtok"] == Price(D("0.75"))
    assert prices["output_mtok"] == Price(D("4.50"))
    assert prices["cache_read_mtok"] == Price(D("0.075"))
    assert "cache_read_mtok" not in models["gpt-5.2-pro"].entries[0].prices


def test_short_and_long_context_rows(models):
    prices = models["gpt-6-cyber"].entries[0].prices
    assert prices["input_mtok"] == _long("20.00", "40.00")
    assert prices["cache_write_mtok"] == Price(D("25.00"))  # long context: "-"
    assert any("Cyber" in n for n in models["gpt-6-cyber"].notes)
    assert any("no long-context" in n for n in models["gpt-5.6-cyber"].notes)


def test_speed_variants(models):
    assert _variant(models["gpt-6-astra"], BATCH)["input_mtok"] == _long("5.00", "10.00")
    assert _variant(models["gpt-5.2"], BATCH)["input_mtok"] == Price(D("0.875"))
    assert _variant(models["o3"], FLEX)["cache_read_mtok"] == Price(D("0.25"))
    assert "cache_read_mtok" not in _variant(models["o3"], BATCH)
    assert _variant(models["gpt-4o"], FAST)["input_mtok"] == Price(D("4.25"))
    assert _variant(models["gpt-6.1-sol"], ULTRAFAST)["output_mtok"] == _long("60.00", "90.00")
    assert _variant(models["gpt-5.3-codex"], FAST)["output_mtok"] == Price(D("28.00"))
    assert FLEX not in [v.when for v in models["gpt-5.2-pro"].variants]
    pro = models["gpt-5.5-pro"]
    assert _variant(pro, BATCH)["input_mtok"] == Price(D("15.00"))  # no long-context batch price
    assert "Batch: no long-context (>272000 input tokens) price listed" in pro.notes


def test_promotion_and_list_prices_become_a_scheduled_variant():
    page = (FIXTURES / "pricing-2026-11-25.md").read_bytes()
    models = {m.id: m for m in po.parse(page, DEPRECATIONS).models}
    astra = models["gpt-6.2-astra"]
    ultrafast = [v for v in astra.variants if v.when == ULTRAFAST]
    assert [(v.start_date, v.basis, v.prices["input_mtok"]) for v in ultrafast] == [
        (date(2027, 3, 1), "published", _long("48.00", "96.00")),
        (None, "unknown", _long("24.00", "48.00"))]
    assert astra.prices_at(date(2027, 2, 28), ULTRAFAST)["output_mtok"].base == D("120.00")
    assert astra.prices_at(date(2027, 3, 1), ULTRAFAST)["output_mtok"].base == D("240.00")
    assert _variant(models["gpt-6-astra"], ULTRAFAST)["input_mtok"] == _long("60.00", "120.00")  # one table
    assert [v.start_date for v in models["gpt-6-astra"].variants if v.when == ULTRAFAST] == [None]


def test_list_prices_without_a_start_date_fail_loudly():
    page = (FIXTURES / "pricing-2026-11-25.md").read_text()
    sentence = next(line for line in page.splitlines() if "starting March 1, 2027" in line)
    with pytest.raises(CollectError, match="no 'starting <date>'"):
        po.parse(page.replace(sentence, "Ultrafast pricing changes later.").encode(), DEPRECATIONS)
    with pytest.raises(CollectError, match="promotion ends"):
        po.parse(page.replace("through February 28, 2027", "through February 20, 2027").encode(), DEPRECATIONS)


def test_tools(models):
    prices = models["gpt-5"].entries[0].prices
    assert prices["web_searches_kcount"] == Price(D("10.00"))
    assert prices["storage_searches_kcount"] == Price(D("2.50"))
    assert any("$25.00 / 1k calls" in n for n in models["gpt-5"].notes)
    assert "web_searches_kcount" not in models["text-embedding-3-small"].entries[0].prices
    assert any("8,000 input tokens" in n for n in models["gpt-4o-mini"].notes)
    assert not any("8,000 input tokens" in n for n in models["gpt-4o"].notes)


def test_prose_notes(result, models):
    regional = "Regional processing (data residency) endpoints are charged a 10% uplift for models released on " \
               "or after March 5, 2026."
    assert regional in models["gpt-6-astra"].notes and regional in models["gpt-6-cyber"].notes
    assert any("GPT-5.6 Sol" in n for n in models["gpt-5.6-sol"].notes)
    assert not any("GPT-5.6 Sol" in n for n in models["gpt-5.6-terra"].notes)
    assert any("Astra for Law" in n for n in models["gpt-6-astra-law"].notes)
    assert not any("Astra for Law" in n for n in models["gpt-6-astra"].notes)
    assert sum("promotional" in w for w in result.warnings) == 2


def test_skipped_tables_are_warned(result):
    skipped = [w for w in result.warnings if "skipped table" in w]
    assert len(skipped) == 7
    assert any("GPT-Live" in w for w in skipped)


def test_section_labels_do_not_leak_into_the_next_table():
    page = po.walk(PRICING.decode())
    live = next(t for t in page.tables if t.header == ["Model", "Price per minute"])
    assert live.subgroup == "GPT-Live" and live.speed is None  # the Images "Batch" tab came just before
    flex = [t for t in page.tables if t.speed == "Flex"]
    assert len(flex) == 2 and all(t.group == "Flagship models" for t in flex)


def test_deprecations_and_snapshots(models):
    # Dated snapshots aren't aliases (OpenAI has priced them differently); they're noted.
    gpt4o = models["gpt-4o"]
    assert gpt4o.aliases == []
    assert any("Deprecated: shutdown 2027-01-14" in n for n in gpt4o.notes)
    assert gpt4o.deprecated and gpt4o.retires_on == date(2027, 1, 14)
    assert models["gpt-5"].retires_on == date(2026, 12, 11)
    assert models["gpt-4o-mini"].deprecated
    assert not models["gpt-6-astra"].deprecated and models["gpt-6-astra"].retires_on is None


def test_threshold_and_mentions():
    assert po.long_context_threshold("Short context: ≤272K input tokens. Long context: >272K input tokens.") == 272000
    assert po.mentions("GPT-6 Astra for Law promotional pricing", "gpt-6-astra-law")
    assert not po.mentions("GPT-6 Astra for Law promotional pricing", "gpt-6-astra")
    assert po.mentions("For gpt-4o-mini and gpt-4.1-mini with", "gpt-4.1-mini")
    assert not po.mentions("For gpt-4o-mini and gpt-4.1-mini with", "gpt-4o")
    assert not po.mentions("GPT-5.6 Sol’s promotional pricing", "gpt-5")


def test_unknown_column_fails_loudly():
    header = b"| Model | Input | Output | Cached input |"
    changed = PRICING.replace(header, header.replace(b"Cached input", b"Audio input"), 1)
    with pytest.raises(CollectError, match="unknown pricing column 'Audio input'"):
        po.parse(changed, DEPRECATIONS)


def test_layout_changes_fail_loudly():
    with pytest.raises(CollectError, match="footnote"):
        po.parse(PRICING.replace(b"Short context: \xe2\x89\xa4272K", b"Short context: up to 272K"), DEPRECATIONS)
    with pytest.raises(CollectError, match="Tools"):
        po.parse(PRICING.replace(b"\nTools\n", b"\nToolbox\n"), DEPRECATIONS)
    with pytest.raises(CollectError, match="can't read price"):
        po.parse(PRICING.replace(b"| gpt-5.2 | $1.75 |", b"| gpt-5.2 | $1.75 / 1K |", 1), DEPRECATIONS)
    with pytest.raises(CollectError, match="threshold"):
        po.parse(PRICING.replace(b"gpt-5.5 (<272K", b"gpt-5.5 (<200K", 1), DEPRECATIONS)


def test_collect_fetches_both_pages():
    pages = {po.PRICING_URL: PRICING, po.DEPRECATIONS_URL: DEPRECATIONS}

    async def fetch(url: str) -> bytes:
        return pages[url]

    collector = po.OpenAIDocsCollector()
    result = asyncio.run(collector.collect(fetch))
    assert collector.id == "openai-docs" and collector.provider_id == "openai"
    assert set(collector.urls) == set(pages)
    assert len(result.models) >= collector.min_models


def test_long_context_threshold_in_a_sentence():
    """The 2026-12-17 page states the threshold as a sentence, not a footnote; both numbers must agree."""
    page = (FIXTURES / "pricing-2026-12-17.md").read_bytes()
    models = {m.id: m for m in po.parse(page, DEPRECATIONS).models}
    assert models["gpt-6.3-astra"].entries[-1].prices["input_mtok"] == _long("8.00", "16.00")
    assert models["gpt-5.6-sol"].entries[-1].prices["input_mtok"] == _long("5.00", "10.00")
    with pytest.raises(CollectError, match="don't agree"):
        po.parse(page.replace(b"Above 272,000 input tokens", b"Above 200,000 input tokens"), DEPRECATIONS)
