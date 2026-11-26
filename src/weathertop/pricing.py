"""Cost of a usage record: the engine behind POST /v1/estimates.

Usage comes in *disjoint buckets*, keyed by genai-prices' usage keys: each token is counted in exactly one
bucket, the most specific that applies. So ``input_tokens`` means uncached text input, and a cache read is
counted only under ``cache_read_tokens``. (Anthropic's usage reports are already disjoint; OpenAI's
``input_tokens`` includes ``cached_tokens``, which must be subtracted.)

Each bucket is priced at the model's most specific priced unit for it (units.py), at the rate of the
request's date and variant (batch, flex, priority). Tiered prices switch on the total input tokens of the
request (every input-token bucket, or ``context_tokens`` when given).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .catalog import Model, RateVersion, Tier
from .units import registry


class UsageError(ValueError):
    pass


@dataclass(frozen=True)
class Line:
    dimension: str  # the usage bucket
    quantity: int
    priced_as: str  # the unit it was priced at (itself, or an ancestor such as input_tokens)
    unit_price: Decimal  # USD per `per`
    per: int
    tier: Tier | None
    cost: Decimal


@dataclass
class Estimate:
    model: Model
    version: RateVersion
    lines: list[Line] = field(default_factory=list)
    unpriced: list[str] = field(default_factory=list)  # buckets with usage the model has no price for

    @property
    def total(self) -> Decimal:
        return sum((line.cost for line in self.lines), Decimal(0))


def known_dimensions() -> list[str]:
    return [u.usage_key for u in registry().units]


def estimate(
    model: Model,
    day: date,
    usage: dict[str, int],
    *,
    context: dict[str, str] | None = None,
    context_tokens: int | None = None,
) -> Estimate:
    reg = registry()
    units = reg.by_usage_key()
    unknown = sorted(k for k in usage if k not in units)
    if unknown:
        raise UsageError(f"unknown usage dimension(s): {', '.join(unknown)}")
    negative = sorted(k for k, v in usage.items() if v < 0)
    if negative:
        raise UsageError(f"negative usage: {', '.join(negative)}")

    prices = model.prices_at(day, context)
    priced_keys = frozenset(prices)
    total_input = context_tokens
    if total_input is None:
        total_input = sum(v for k, v in usage.items() if reg.is_input_token(k))

    result = Estimate(model=model, version=model.version_at(day))
    for key, quantity in usage.items():
        if quantity == 0:
            continue
        unit = reg.pricing_unit(key, priced_keys)
        if unit is None:
            result.unpriced.append(key)
            continue
        unit_price, tier = prices[unit.price_key].at(total_input)
        result.lines.append(
            Line(key, quantity, unit.usage_key, unit_price, unit.per, tier, unit_price * quantity / unit.per)
        )
    return result
