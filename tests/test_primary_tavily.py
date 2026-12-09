"""Tavily's docs credits page -> one rate card priced per credit, the credits per call as notes, drift guard."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from weathertop import pricing
from weathertop import primary_tavily as ptv
from weathertop.catalog import Price
from weathertop.collector import CollectError

FIXTURES = Path(__file__).parent / "fixtures" / "primary" / "tavily"
CREDITS = (FIXTURES / "api-credits.md").read_text(encoding="utf-8")

D = Decimal


def parse(text: str = CREDITS):
    return ptv.parse(text.encode())


@pytest.fixture(scope="module")
def result():
    return parse()


def test_one_rate_card_priced_per_credit(result):
    assert result.warnings == []
    [m] = result.models
    assert (m.id, m.provider_id, m.source, m.source_url) == ("credits", "tavily", "tavily-docs", ptv.CREDITS_URL)
    assert len(m.entries) == 1 and m.entries[0].start_date is None and m.entries[0].basis == "unknown"
    assert m.entries[0].prices == {"credits": Price(D("0.008"))}
    assert m.variants == [] and m.aliases == []


def test_credits_per_call_are_notes(result):
    notes = result.models[0].notes
    assert "Search: Basic Search (basic): Each request costs 1 API credit." in notes
    assert "Search: Advanced Search (advanced): Each request costs 2 API credits." in notes
    assert any(n.startswith("Extract: ") for n in notes) and any(n.startswith("Map: ") for n in notes)
    assert "Crawl: Crawl Cost = Mapping Cost + Extraction Cost" in notes
    assert "Research (model=pro): Per-request maximum: 250 credits" in notes
    assert not any("$30" in n for n in notes)  # monthly plans aren't represented


def test_usage_in_credits_is_priced(result):
    [m] = result.models
    est = pricing.estimate(m, date(2026, 12, 9), {"credits": 1250})
    assert est.total == D("10")


def test_a_changed_price_line_is_a_layout_change():
    with pytest.raises(CollectError, match="per credit"):
        parse(CREDITS.replace("**Pay-as-you-go**: \\$0.008 per credit", "**Pay-as-you-go**: from \\$0.008"))


def test_the_plan_table_must_agree():
    with pytest.raises(CollectError, match="doesn't match"):
        parse(CREDITS.replace("| \\$0.008 / Credit | \\$0.008 |", "| \\$0.009 / Credit | \\$0.009 |"))


def test_no_credit_costs_is_a_layout_change():
    head = CREDITS.split("## API Credits Costs")[0]
    with pytest.raises(CollectError, match="credits per call"):
        parse(head)


def test_a_dollar_amount_elsewhere_is_a_warning():
    r = parse(CREDITS + "\n## Add-ons\n\nPriority support is \\$99 a month.\n")
    assert r.warnings == ["tavily: section 'Add-ons' quotes prices this collector doesn't represent"]
