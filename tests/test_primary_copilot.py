"""GitHub Copilot primary collector (github/docs), offline on fixtures from tests/fixtures/primary/copilot."""

import asyncio
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from weathertop import primary_copilot as pc
from weathertop.catalog import Price, Tier
from weathertop.collector import CollectError

FIX = Path(__file__).parent / "fixtures" / "primary" / "copilot"
TODAY = date(2026, 11, 16)
D = Decimal

FILES = {
    pc.PRICING_URL: "copilot__models-and-pricing.yml",
    pc.IMAGE_URL: "copilot__image-models-and-pricing.yml",
    pc.DEPRECATIONS_URL: "copilot__model-deprecation-history.yml",
    pc.RELEASE_URL: "copilot__model-release-status.yml",
    pc.VARIABLES_URL: "variables__copilot.yml",
    pc.PRODUCT_URL: "variables__product.yml",
    pc.PAGE_URL: "copilot-billing__models-and-pricing.md",
    pc.COMMITS_URL: "history/commits.json",
}
COMMITS = json.loads((FIX / "history" / "commits.json").read_bytes())
for _c in COMMITS:
    FILES[pc.raw_url(pc.PRICING_PATH, _c["sha"])] = f"history/{_c['sha']}.yml"


def read(name: str) -> bytes:
    return (FIX / name).read_bytes()


def fake_fetch(fail: set[str] = frozenset()):
    async def fetch(url: str) -> bytes:
        if url in fail:
            raise RuntimeError("HTTP 403: rate limit exceeded")
        return read(FILES[url])

    return fetch


def collect(fail: set[str] = frozenset()):
    return asyncio.run(pc.CopilotCollector(today=TODAY).collect(fake_fetch(fail)))


@pytest.fixture(scope="module")
def result():
    return collect()


def by_id(result, mid):
    return next(m for m in result.models if m.id == mid)


# ---- current prices --------------------------------------------------------------------------------------


def test_model_ids_from_display_names():
    assert pc.model_ref("Gemini 3.8 Flash[^gemini-flash-promo]") == "gemini-3.8-flash"
    assert pc.model_ref("Claude Opus 4.8 (fast mode) (preview)") == "claude-opus-4.8-fast-mode"
    assert pc.model_ref("GPT-5.4 nano") == "gpt-5.4-nano"


def test_prices_and_long_context_tier():
    rows = pc.parse_pricing(read("copilot__models-and-pricing.yml"))
    grok = rows["grok-4.5"].prices
    # '≤ 200K' row: $2.00 / $0.50 / $6.00; '> 200K' row: $4.00 / $1.00 / $12.00
    assert grok["input_mtok"] == Price(D("2.00"), (Tier(200_000, D("4.00")),))
    assert grok["cache_read_mtok"] == Price(D("0.50"), (Tier(200_000, D("1.00")),))
    assert grok["output_mtok"] == Price(D("6.00"), (Tier(200_000, D("12.00")),))
    sol = rows["gpt-5.6-sol"].prices
    assert sol["input_mtok"] == Price(D("4.00"), (Tier(272_000, D("8.00")),))
    assert sol["output_mtok"] == Price(D("20.00"), (Tier(272_000, D("30.00")),))
    codex = rows["gpt-5.3-codex"].prices  # cache_write: Not applicable
    assert codex == {"input_mtok": Price(D("1.75")), "cache_read_mtok": Price(D("0.175")),
                     "output_mtok": Price(D("14.00"))}


def test_fast_mode_is_its_own_model(result):
    fast = by_id(result, "claude-opus-4.8-fast-mode")
    assert fast.name == "Claude Opus 4.8 (fast mode) (preview)"
    assert fast.entries[-1].prices["input_mtok"].base == D("10.00")


def test_image_model_prices(result):
    img = by_id(result, "gpt-image-2.5-flare")
    assert img.entries[0].prices == {
        "input_mtok": Price(D("5.00")), "cache_read_mtok": Price(D("1.25")), "input_image_mtok": Price(D("8.00")),
        "cache_image_read_mtok": Price(D("2.00")), "output_image_mtok": Price(D("30.00")),
    }
    assert img.source == pc.ID and img.source_url == pc.IMAGE_URL
    assert "Release status: Public preview." in img.notes


def test_footnote_with_scheduled_price_is_published(result):
    carbon = by_id(result, "gemini-4-carbon")
    last = carbon.entries[-1]
    assert (last.start_date, last.basis) == (date(2026, 12, 1), "published")
    assert last.prices["input_mtok"].base == D("4.00")
    assert last.prices["cache_read_mtok"].base == D("0.20")
    assert last.prices["output_mtok"].base == D("20.00")
    assert carbon.prices_at(date(2026, 11, 30))["input_mtok"].base == D("2.00")
    assert any("promotional pricing" in n for n in carbon.notes)
    argon = by_id(result, "gemini-4-argon")  # promo footnote without a later price: a note only
    assert all(e.basis != "published" for e in argon.entries)
    assert any("until December 1, 2026" in n for n in argon.notes)


def test_retirement_dates(result):
    opus = by_id(result, "claude-opus-4.8")
    assert opus.retires_on == date(2026, 11, 16) and opus.deprecated


def test_credits_note(result):
    assert any("GitHub AI Credits ($0.01 each)" in n and "2026-06-01" in n for n in by_id(result, "grok-4.5").notes)


# ---- history ---------------------------------------------------------------------------------------------


def test_commits_oldest_first():
    commits = pc.parse_commits(read("history/commits.json"))
    assert [d for _, d in commits] == [date(2026, 4, 27), date(2026, 7, 9), date(2026, 8, 20), date(2026, 8, 21)]


def test_history_observed_entries_and_price_changes(result):
    sol = by_id(result, "gpt-5.6-sol")
    got = [(e.start_date, e.basis, e.prices["input_mtok"].base) for e in sol.entries]
    assert got == [
        (date(2026, 7, 9), "observed", D("5.00")),  # first listed
        (date(2026, 8, 20), "observed", D("2.50")),  # 50% promotion
        (date(2026, 8, 21), "observed", D("2.00")),  # new list rates
        (TODAY, "observed", D("4.00")),  # the fixture's history stops before the current file
    ]
    assert sol.entries[0].prices["input_mtok"].tiers == (Tier(272_000, D("10.00")),)
    assert all(e.source == pc.ID for e in sol.entries)
    assert any("gpt-5.6-sol current prices differ" in w for w in result.warnings)
    assert any("no primary-source price before that" in n for n in sol.notes)
    haiku = by_id(result, "claude-haiku-4.5")  # unchanged since the file's first commit
    assert [(e.start_date, e.basis) for e in haiku.entries] == [(date(2026, 4, 27), "observed")]


def test_history_keeps_removed_models(result):
    gpt41 = by_id(result, "gpt-4.1")
    assert gpt41.deprecated and gpt41.retires_on == date(2026, 6, 1)
    assert [(e.start_date, e.prices["input_mtok"].base) for e in gpt41.entries] == [(date(2026, 4, 27), D("2.00"))]
    assert any("No longer in GitHub's pricing file" in n for n in gpt41.notes)


def test_same_day_commits_last_one_wins():
    a = {"m": pc.Row("m", "M", {"input_mtok": Price(D(1))})}
    b = {"m": pc.Row("m", "M", {"input_mtok": Price(D(2))})}
    hist = pc.build_history([(date(2026, 5, 1), a), (date(2026, 5, 2), a), (date(2026, 5, 2), b)])
    assert [(e.start_date, e.prices["input_mtok"].base) for e in hist["m"].entries] == [
        (date(2026, 5, 1), D(1)), (date(2026, 5, 2), D(2))]


def test_commits_api_failure_serves_current_prices():
    result = collect(fail={pc.COMMITS_URL})
    sol = by_id(result, "gpt-5.6-sol")
    assert [(e.start_date, e.basis) for e in sol.entries] == [(None, "unknown")]
    assert sol.entries[0].prices["input_mtok"].base == D("4.00")
    assert any("no price history" in w and "403" in w for w in result.warnings)
    assert not any(m.id == "gpt-4.1" for m in result.models)


def test_unparseable_history_version_is_skipped():
    async def fetch(url: str) -> bytes:
        if url == pc.raw_url(pc.PRICING_PATH, COMMITS[0]["sha"]):
            return b"- model: [unclosed"
        return read(FILES[url])

    result = asyncio.run(pc.CopilotCollector(today=TODAY).collect(fetch))
    assert any("skipped" in w and COMMITS[0]["sha"][:10] in w for w in result.warnings)
    assert len(result.models) >= pc.CopilotCollector.min_models


def test_collect_meets_min_models(result):
    assert len(result.models) >= pc.CopilotCollector.min_models
    assert all(m.provider_id == "github-copilot" and m.source == pc.ID for m in result.models)


def test_missing_credit_value_raises():
    with pytest.raises(CollectError, match="AI Credit"):
        pc.credit_value({})


def test_pricing_not_yaml_list_raises():
    with pytest.raises(CollectError):
        pc.parse_pricing(b"just: a mapping\n")
