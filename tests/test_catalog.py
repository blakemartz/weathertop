"""Price history, matching and units, against the genai-prices fixture (tests/fixtures/README.md)."""

from datetime import date
from decimal import Decimal

from weathertop.units import registry


def test_providers_loaded(repo):
    providers = {p.id: p for p in repo.providers()}
    assert set(providers) == {"openai", "anthropic", "google", "github-copilot", "xai", "typesafe"}
    assert all(len(p.models) > 20 for pid, p in providers.items() if pid != "typesafe")
    assert {m.id for m in providers["typesafe"].models} == {"jev-1.13.0", "jev-1.14.0"}


def test_history_records_dated_changes(repo):
    # claude-opus-4-6: the >200k-token tier ended on 2026-03-13; batch prices are recorded from 2026-10-14.
    m = repo.find_model("anthropic", "claude-opus-4-6")
    versions = m.versions()
    assert [v.effective_from for v in versions] == [None, date(2026, 3, 13), date(2026, 10, 14)]
    assert versions[0].prices["input_mtok"].tiers  # tiered before
    assert not versions[1].prices["input_mtok"].tiers
    assert versions[1].variants == ()
    assert versions[2].variants[0][0] == {"processing": "batch"}
    assert versions[2].variants[0][1]["input_mtok"].base == Decimal("2.5")
    # Versions tile time: each ends where the next starts.
    assert [v.effective_to for v in versions] == [date(2026, 3, 13), date(2026, 10, 14), None]


def test_scheduled_future_prices(repo):
    # gemini-3.7-flash: introductory rates through 2026-12-31, list rates from 2027-01-01.
    m = repo.find_model("google", "gemini-3.7-flash")
    current, scheduled = m.version_at(date(2026, 11, 16)), m.version_at(date(2027, 1, 1))
    assert current.prices["input_mtok"].base == Decimal("0.75")
    assert scheduled.prices["input_mtok"].base == Decimal("1.5")
    assert scheduled.status(date(2026, 11, 16)) == "scheduled"
    assert current.status(date(2026, 11, 16)) == "current"


def test_matching(repo):
    assert repo.find_model("anthropic", "claude-opus-4-6").id == "claude-opus-4-6"
    assert repo.find_model("anthropic", "anthropic/claude-opus-4-6").id == "claude-opus-4-6"
    assert repo.find_model("google", "models/gemini-2.5-pro").id == "gemini-2.5-pro"
    assert repo.find_model("google", "gemini-2.5-pro-tts").id == "gemini-2.5-pro-tts"  # not the base model
    assert repo.find_model("openai", "GPT-4o").id == "gpt-4o"
    assert repo.find_model("openai", "no-such-model") is None


def test_unit_fallback_to_nearest_priced_ancestor():
    reg = registry()
    priced = frozenset({"input_mtok", "output_mtok", "cache_read_mtok"})
    assert reg.pricing_unit("input_audio_tokens", priced).usage_key == "input_tokens"
    assert reg.pricing_unit("cache_audio_read_tokens", priced).usage_key == "cache_read_tokens"
    assert reg.pricing_unit("cache_write_1h_tokens", priced).usage_key == "input_tokens"
    assert reg.pricing_unit("web_searches", priced) is None
