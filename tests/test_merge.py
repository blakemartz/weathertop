"""Primary prices with secondary history (merge.py), and how the repository accepts collector results."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from weathertop.catalog import Model, Price, PriceEntry, Variant
from weathertop.collector import CollectError, CollectResult
from weathertop.repo import InMemoryRepository
from weathertop.settings import Settings

from .conftest import fixture_bytes

TODAY = date(2026, 11, 16)


class FakeCollector:
    id = "fake-openai"
    provider_id = "openai"
    urls = ["https://example.test/openai-pricing.md"]
    min_models = 1

    def __init__(self, result: CollectResult | None = None):
        self.result = result

    async def collect(self, fetch):
        return self.result


def primary_model(model_id: str, provider: str = "openai", *, start: date | None = None, basis: str = "unknown",
                  variants: list[Variant] | None = None, **prices: str) -> Model:
    return Model(id=model_id, provider_id=provider, name=None, description=None, context_window=None,
                 deprecated=False, price_comments=None, match=None,
                 entries=[PriceEntry(start, {k: Price(Decimal(v)) for k, v in prices.items()}, basis, "fake-openai")],
                 variants=variants or [], source="fake-openai", source_url="https://example.test/openai-pricing.md")


def _repo(*models: Model) -> InMemoryRepository:
    repo = InMemoryRepository(Settings(refresh_on_start=False, litellm_url=""), collectors=[FakeCollector()])
    repo.load("genai-prices", fixture_bytes("genai-prices-v2.json"))
    repo.set_result("fake-openai", CollectResult(models=list(models)))
    return repo


def test_agreeing_primary_takes_its_start_date_from_secondary_history():
    # genai-prices: gpt-5.5-cyber gained a cache-read price on 2026-10-19 (input 12.5, cache 1.25, output 75).
    repo = _repo(primary_model("gpt-5.5-cyber", input_mtok="12.5", cache_read_mtok="1.25", output_mtok="75"))
    m = repo.find_model("openai", "gpt-5.5-cyber")
    versions = m.versions()
    assert [(v.effective_from, v.basis, v.source) for v in versions] == [
        (None, "unknown", "genai-prices"), (date(2026, 10, 19), "secondary", "fake-openai")]
    assert "cache_read_mtok" not in versions[0].prices


def test_disagreeing_primary_starts_when_observed():
    repo = _repo(primary_model("gpt-4o", input_mtok="3", output_mtok="10"))
    m = repo.find_model("openai", "gpt-4o")
    today = datetime.now(UTC).date()  # the repository dates observations in UTC (failed on US evenings)
    current = m.version_at(today)
    assert (current.effective_from, current.basis, current.source) == (today, "observed", "fake-openai")
    assert current.prices["input_mtok"].base == Decimal("3")
    earlier = m.version_at(date(2026, 1, 1))  # before we observed it: genai-prices' price
    assert earlier.prices["input_mtok"].base == Decimal("2.5") and earlier.source == "genai-prices"


def test_dated_primary_history_keeps_older_secondary_entries_and_variants_switch_over():
    batch = Variant({"processing": "batch"}, {"input_mtok": Price(Decimal("1.5"))}, None, "unknown", "fake-openai")
    repo = _repo(primary_model("gpt-4o", start=date(2026, 6, 1), basis="observed", variants=[batch],
                               input_mtok="3", output_mtok="10"))
    m = repo.find_model("openai", "gpt-4o")
    before, after = m.version_at(date(2026, 5, 31)), m.version_at(date(2026, 6, 1))
    assert before.source == "genai-prices" and after.basis == "observed"
    # Primary batch prices apply from primary coverage on; genai-prices' batch prices end there.
    assert m.prices_at(date(2026, 6, 2), {"processing": "batch"})["input_mtok"].base == Decimal("1.5")
    old_batch = m.prices_at(date(2026, 5, 1), {"processing": "batch"})["input_mtok"].base
    assert old_batch != Decimal("1.5")


def test_secondary_match_rules_become_a_fallback_for_matching():
    repo = _repo(primary_model("gpt-4o", input_mtok="2.5", output_mtok="10"))
    assert repo.find_model("openai", "gpt-4o-2024-08-06").id == "gpt-4o"  # dated id: canonical stripping
    assert repo.find_model("openai", "openai/gpt-4o@2024-08-06").id == "gpt-4o"


def test_fallback():
    repo = _repo(primary_model("gpt-4o", input_mtok="2.5", output_mtok="10"))
    assert repo.provider_state("openai").sources == ["fake-openai"]
    assert repo.provider_state("anthropic").fallback  # no anthropic collector here
    assert repo.provider_state("devin").sources == []  # no collector and nothing to fall back to
    assert repo.provider("devin") is None


def test_collector_results_that_look_broken_are_rejected():
    repo = _repo(*(primary_model(m, input_mtok="1", output_mtok="2") for m in ("gpt-4o", "gpt-4.1", "gpt-5", "o3")))
    with pytest.raises(CollectError, match="under half"):
        repo.set_result("fake-openai", CollectResult(models=[primary_model("gpt-4o", input_mtok="2.5")]))
    assert repo.find_model("openai", "gpt-5") is not None  # the last good result stays
    with pytest.raises(CollectError, match="provider"):
        repo.set_result("fake-openai", CollectResult(models=[
            primary_model(m, provider="anthropic", input_mtok="1") for m in ("a", "b", "c", "d")]))
