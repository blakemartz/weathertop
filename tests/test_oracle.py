"""Our pricing engine against genai-prices' own calculator, on the same data (the fixture).

genai-prices' usage is cumulative (input_tokens includes cache reads); ours is disjoint buckets. Each of
their keys is the sum of our buckets it is an ancestor of.
"""

import json
import warnings
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from genai_prices import types as gp_types

from weathertop import merge, pricing
from weathertop.units import registry

from .conftest import fixture_bytes

DATES = [date(2025, 6, 1), date(2026, 3, 1), date(2026, 3, 13), date(2026, 11, 16), date(2027, 2, 1)]
CONTEXTS = [None, {"processing": "batch"}, {"service_tier": "flex"}, {"service_tier": "priority"}, {"speed": "fast"}]
USAGES = [
    {"input_tokens": 1000, "output_tokens": 500},
    # Crosses the 200k / 272k long-context tiers, with cache reads and both cache-write TTLs.
    {"input_tokens": 150_000, "cache_read_tokens": 120_000, "cache_write_tokens": 10_000,
     "cache_write_1h_tokens": 5_000, "output_tokens": 2_000},
    {"input_tokens": 100, "input_audio_tokens": 3_000, "output_tokens": 50},
    {"input_tokens": 10, "output_tokens": 10, "web_searches": 3},
]


def _their_usage(ours: dict[str, int]) -> dict[str, int]:
    reg = registry()
    units = reg.by_usage_key()
    reported = gp_types._reported_usage_keys()
    out: dict[str, int] = {}
    for unit in reg.units:
        if unit.usage_key not in reported:
            continue
        total = sum(v for k, v in ours.items() if unit.is_ancestor_of(units[k]))
        if total:
            out[unit.usage_key] = total
    return out


@pytest.fixture(scope="module")
def their_providers():
    return {p.id: p for p in gp_types._providers_from_raw(json.loads(fixture_bytes("genai-prices-v2.json")))}


def test_estimates_match_genai_prices(repo, their_providers):
    compared = skipped = 0
    mismatches = []
    for provider in repo.providers():
        theirs = their_providers[merge.SECONDARY_PROVIDER[provider.id]]
        for model in provider.models:
            their_model = next(m for m in theirs.models if m.id == model.id)
            for day in DATES:
                ts = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
                for ctx in CONTEXTS:
                    for usage in USAGES:
                        ours = pricing.estimate(model, day, usage, context=ctx)
                        try:
                            with warnings.catch_warnings():
                                warnings.simplefilter("ignore")
                                calc = their_model.calc_price(gp_types.Usage(**_their_usage(usage)), theirs,
                                                              genai_request_timestamp=ts, price_context=ctx)
                        except Exception:
                            skipped += 1  # genai-prices refuses usage the model can't price (e.g. no audio)
                            continue
                        compared += 1
                        if abs(ours.total - calc.total_price) > Decimal("1e-12"):
                            mismatches.append((provider.id, model.id, day, ctx, usage, ours.total, calc.total_price))
    print(f"compared {compared}, skipped {skipped}")
    assert compared > 5000, (compared, skipped)
    assert not mismatches, mismatches[:10]
