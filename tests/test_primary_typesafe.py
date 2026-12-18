"""TypeSafe's docs models page -> models: the transposed table, free output, aliases, drift guard."""

import asyncio
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from weathertop import pricing
from weathertop import primary_typesafe as pt
from weathertop.catalog import Price
from weathertop.collector import CollectError

FIXTURES = Path(__file__).parent / "fixtures" / "primary" / "typesafe"
MODELS = (FIXTURES / "models.md").read_bytes()
TODAY = date(2026, 11, 28)

D = Decimal


@pytest.fixture(scope="module")
def result():
    return pt.parse(MODELS, today=TODAY)


@pytest.fixture(scope="module")
def models(result):
    return {m.id: m for m in result.models}


def test_every_model_column(models, result):
    assert list(models) == ["jev-1.14.0", "jev-1.13.0"]
    assert models["jev-1.14.0"].name == "Jev 1.14"
    for m in models.values():
        assert m.provider_id == "typesafe" and m.source == "typesafe-docs" and m.source_url == pt.MODELS_URL
        assert len(m.entries) == 1 and m.entries[0].start_date is None and m.entries[0].basis == "unknown"
        assert m.variants == [] and m.context_window == 64_000
    assert result.warnings == []


def test_input_priced_per_token_and_output_free(models):
    prices = models["jev-1.14.0"].entries[0].prices
    assert prices == {"input_mtok": Price(D("0.042")), "output_mtok": Price(D(0))}  # free, not missing
    cost = pricing.estimate(models["jev-1.13.0"], TODAY, {"input_tokens": 1_000_000_000, "output_tokens": 5_000})
    assert cost.total == D("42")  # $42 per billion input tokens


def test_aliases(models):
    assert models["jev-1.14.0"].aliases == ["jev-latest", "jev-preview"]
    assert models["jev-1.13.0"].aliases == []


def test_notes(models):
    jev = models["jev-1.14.0"]
    assert "Jev 1.14 is the newest Jev release, available from October 14, 2026." in jev.notes
    assert "Context length: 64k per-request / 32k per-question" in jev.notes
    assert any("Long context costs the same per token" in n for n in jev.notes)
    assert not any("newest" in n for n in models["jev-1.13.0"].notes)


def test_a_model_not_yet_available_warns():
    early = pt.parse(MODELS, today=date(2026, 10, 1))
    assert any("Jev 1.14 isn't available yet" in w for w in early.warnings)


def test_collector():
    async def fetch(url):
        assert url == pt.MODELS_URL
        return MODELS

    assert len(asyncio.run(pt.TypeSafeDocsCollector().collect(fetch)).models) == 2


def test_alias_to_an_unknown_model_warns():
    changed = MODELS.replace(b"| `jev-preview` | `jev-1.14.0` |", b"| `jev-preview` | `jev-1.15.0` |")
    assert changed != MODELS
    result = pt.parse(changed, today=TODAY)
    assert any("jev-1.15.0" in w for w in result.warnings)


@pytest.mark.parametrize(("old", "new"), [
    (b"| Price (per Btok / per Mtok) | \\$42 / \\$0.042 | \\$42 / \\$0.042 |",
     b"| Price (per Btok / per Mtok) | \\$42 / \\$0.042 | \\$40 / \\$0.042 |"),  # the two figures disagree
    (b"| Price (per Btok / per Mtok) |", b"| Price (per Mtok) |"),  # an unknown row label
    (b"| Model ID |", b"| ID |"),
    (b"\\$42 / \\$0.042 | \\$42", b"42 USD | \\$42"),  # an unreadable price
    (b"| | Jev 1.14 | Jev 1.13 |", b"| Model | Jev 1.14 | Jev 1.13 |"),  # not transposed any more
    (b"## Current models", b"## Models"),
    (b"Output tokens are free.", b"Output tokens are billed at the input rate."),
    (b"| Alias | Points to | Meaning |", b"| Alias | Target | Meaning |"),
])
def test_unknown_layout_raises(old, new):
    assert old in MODELS, old
    with pytest.raises(CollectError):
        pt.parse(MODELS.replace(old, new, 1), today=TODAY)


DEC17 = (FIXTURES / "models-2026-12-17.md").read_bytes()
REGIONAL = {"region": "regional"}


@pytest.fixture(scope="module")
def dec17():
    return pt.parse(DEC17, today=date(2026, 12, 17))


def test_introductory_rate_then_the_standard_rate(dec17):
    """'The introductory rate for jev-1.16.0 is $0.021 ... The standard rate of $0.042 ... starting January 1,
    2027': the introductory price now, the standard price from that day, published."""
    assert dec17.warnings == []
    jev = {m.id: m for m in dec17.models}["jev-1.16.0"]
    assert [(e.start_date, e.basis, e.prices["input_mtok"]) for e in jev.entries] == [
        (None, "unknown", Price(D("0.021"))), (date(2027, 1, 1), "published", Price(D("0.042")))]
    assert jev.prices_at(date(2026, 12, 31))["output_mtok"] == Price(D(0))
    assert "Long-term support: LTSafe (24 months)" in jev.notes


def test_us_only_endpoint_is_a_regional_variant(dec17):
    models = {m.id: m for m in dec17.models}
    assert list(models) == ["jev-1.16.0", "jev-1.14.0", "jev-1.13.0"]
    assert models["jev-1.14.0"].prices_at(date(2026, 12, 17), REGIONAL)["input_mtok"] == Price(D("0.0462"))
    jev = models["jev-1.16.0"]
    assert jev.prices_at(date(2026, 12, 17), REGIONAL)["input_mtok"] == Price(D("0.0231"))
    assert jev.prices_at(date(2027, 1, 1), REGIONAL)["input_mtok"] == Price(D("0.0462"))
    assert not any("Long-term support" in n for n in models["jev-1.14.0"].notes)  # a dash: no note


def test_a_promotion_that_disagrees_with_the_table_warns():
    changed = DEC17.replace(b"The standard rate of \\$0.042", b"The standard rate of \\$0.05")
    assert changed != DEC17
    result = pt.parse(changed, today=date(2026, 12, 17))
    jev = {m.id: m for m in result.models}["jev-1.16.0"]
    assert len(jev.entries) == 1 and jev.entries[0].prices["input_mtok"] == Price(D("0.042"))
    assert any("the table's price stands" in w for w in result.warnings)


def test_an_unreadable_regional_multiple_warns():
    changed = DEC17.replace("cost **1.1× the model’s rate**".encode(), b"cost a little more")
    assert changed != DEC17
    result = pt.parse(changed, today=date(2026, 12, 17))
    assert all(m.variants == [] for m in result.models)
    assert any("no regional variant" in w for w in result.warnings)
