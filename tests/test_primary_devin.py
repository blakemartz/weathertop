"""Devin primary collector (docs.devin.ai), offline on fixtures from tests/fixtures/primary/devin."""

import asyncio
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from weathertop import primary_devin as pdv
from weathertop.catalog import Price
from weathertop.collector import CollectError

FIX = Path(__file__).parent / "fixtures" / "primary" / "devin"
D = Decimal
FILES = {pdv.MODELS_URL: "models.html"}
ENT = {"plan": "enterprise"}


def read(name: str) -> bytes:
    return (FIX / name).read_bytes()


def collect():
    async def fetch(url: str) -> bytes:
        return read(FILES[url])

    return asyncio.run(pdv.DevinCollector().collect(fetch))


@pytest.fixture(scope="module")
def result():
    return collect()


def by_id(result, mid):
    return next(m for m in result.models if m.id == mid)


# ---- models ----------------------------------------------------------------------------------------------


def test_records_parsed(result):
    records = pdv.parse_records(read("models.html"))
    assert {r["tier"] for r in records} == {pdv.PRO_TIER, pdv.ENTERPRISE_TIER}
    assert len(result.models) >= pdv.DevinCollector.min_models
    assert all(m.provider_id == "devin" and m.source == pdv.ID for m in result.models)


def test_enterprise_variant(result):
    kimi = by_id(result, "kimi-k2-6")
    assert kimi.name == "Kimi K2.6"
    assert kimi.entries[0].prices == {"input_mtok": Price(D("0.95")), "cache_read_mtok": Price(D("0.16")),
                                      "cache_write_mtok": Price(D(0)), "output_mtok": Price(D(4))}
    (variant,) = kimi.variants
    assert variant.when == ENT and variant.start_date is None
    assert variant.prices == {"input_mtok": Price(D("0.8")), "cache_read_mtok": Price(D("0.1")),
                              "output_mtok": Price(D(2))}
    assert kimi.prices_at(date(2026, 11, 16), ENT)["input_mtok"].base == D("0.8")
    assert kimi.prices_at(date(2026, 11, 16), ENT)["cache_write_mtok"].base == D(0)
    opus = by_id(result, "claude-opus-4-8-high")  # same rates on both tiers: no variant
    assert opus.variants == []
    assert any("35 credits per message" in n for n in opus.notes)


def test_dated_change_for_both_plans(result):
    """'GPT-5.6 Sol's standard-context rates change on November 21, 2026 ... from $4 to $5 ... from $20 to $30.'"""
    sol = by_id(result, "gpt-5-6-sol-high")
    first, change = sol.entries
    assert first.prices["input_mtok"].base == D(4) and first.start_date is None
    assert (change.start_date, change.basis) == (date(2026, 11, 21), "published")
    assert (change.prices["input_mtok"].base, change.prices["output_mtok"].base) == (D(5), D(30))
    assert change.prices["cache_read_mtok"].base == D("0.4")  # not mentioned: unchanged
    fast = by_id(result, "gpt-5-6-sol-high-priority")  # "Fast mode costs twice those rates."
    assert (fast.entries[-1].prices["input_mtok"].base, fast.entries[-1].prices["output_mtok"].base) == (D(10), D(60))
    assert sol.prices_at(date(2026, 11, 22), ENT)["input_mtok"].base == D(5)


def test_dated_promotions_per_tab(result):
    flash = by_id(result, "swe-2-flash-medium")
    # Self-serve: free until December 4, 2026 at 18:00 UTC, then $0.10 / $0.01 / $0.125 / $0.50.
    assert flash.entries[0].prices["input_mtok"].base == D(0)
    end = flash.entries[-1]
    assert (end.start_date, end.basis) == (date(2026, 12, 5), "published")
    assert end.prices == {"input_mtok": Price(D("0.10")), "cache_read_mtok": Price(D("0.01")),
                          "cache_write_mtok": Price(D("0.125")), "output_mtok": Price(D("0.50"))}
    # Enterprise: 25% off until November 18, 2026 at 18:00 UTC, then the same rates.
    assert flash.prices_at(date(2026, 11, 18), ENT)["input_mtok"].base == D("0.075")
    assert flash.prices_at(date(2026, 11, 19), ENT)["input_mtok"].base == D("0.10")
    swe2 = by_id(result, "swe-2-medium")
    # Self-serve: free through November 30, 2026, then $3.00 input / $15.00 output / $0.30 cache input.
    assert [(e.start_date, e.prices["input_mtok"].base) for e in swe2.entries] == [
        (None, D(0)), (date(2026, 12, 1), D("3.00"))]
    # Enterprise: $0.50 input through December 31, 2026, then list pricing.
    assert swe2.prices_at(date(2026, 12, 31), ENT)["input_mtok"].base == D("0.5")
    assert swe2.prices_at(date(2027, 1, 1), ENT)["output_mtok"].base == D("15.00")


def test_promotion_without_new_price_is_a_note(result):
    argon = by_id(result, "gemini-4-argon-high")
    assert any(n.startswith("Enterprise (ACUs): Gemini 4 Argon is 50% off") for n in argon.notes)


def test_parse_change_dates():
    ch = pdv.parse_change("pro", "X is free through November 30, 2026. List pricing ($3.00/1M input) applies "
                                 "afterward.")
    assert ch.start == date(2026, 12, 1) and ch.prices == {"input_mtok": D("3.00")}
    ch = pdv.parse_change("pro", "X costs $1/1M input until December 1, 2026 at 08:00 UTC. Regular pricing ($4.00 "
                                 "input and $0.20 cache reads per million tokens) applies afterward.")
    assert ch.start == date(2026, 12, 1) and ch.prices == {"input_mtok": D("4.00"), "cache_read_mtok": D("0.20")}
    assert pdv.parse_change("pro", "X is 50% off list price until December 1, 2026.") is None


def test_family_names():
    assert pdv.family("GPT-5.6 Sol High Thinking Fast") == ("GPT-5.6 Sol", True)
    assert pdv.family("SWE-2 Flash Medium") == ("SWE-2 Flash", False)
    assert pdv.families_in("SWE-2 Flash is free.", ["SWE-2", "SWE-2 Flash"]) == ["SWE-2 Flash"]


def test_missing_embedded_data_raises():
    with pytest.raises(CollectError, match="embedded model cost data"):
        pdv.build_models(b"<html><body><p>No data</p></body></html>")
