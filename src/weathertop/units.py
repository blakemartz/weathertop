"""Billable units, from genai-prices' unit registry (units.yml, vendored next to this file).

A unit's *dimensions* say what it is (``{family: tokens, direction: input, token_type: cache_read}``).
A unit is an ancestor of another when its dimensions are a subset of the other's: ``input_tokens`` is an
ancestor of ``cache_read_tokens``. A usage count is priced at its *nearest priced ancestor* (itself, if
the model prices it): audio input tokens on a model without an audio price cost the input-token price.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Unit:
    usage_key: str  # what usage is reported as, and our API's dimension name: "cache_read_tokens"
    price_key: str  # genai-prices' key under `prices:`: "cache_read_mtok"
    per: int  # one price covers this many counts: 1_000_000 tokens, 1_000 searches
    dimensions: frozenset[tuple[str, str]]

    @property
    def family(self) -> str:
        return dict(self.dimensions)["family"]

    @property
    def direction(self) -> str | None:
        return dict(self.dimensions).get("direction")

    def is_ancestor_of(self, other: Unit) -> bool:
        return self.dimensions <= other.dimensions


@dataclass(frozen=True)
class UnitRegistry:
    units: tuple[Unit, ...]
    _by_usage: dict[str, Unit] = field(init=False, repr=False, compare=False)
    _by_price: dict[str, Unit] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_by_usage", {u.usage_key: u for u in self.units})
        object.__setattr__(self, "_by_price", {u.price_key: u for u in self.units})

    def by_usage_key(self) -> dict[str, Unit]:
        return self._by_usage

    def by_price_key(self) -> dict[str, Unit]:
        return self._by_price

    def pricing_unit(self, usage_key: str, priced_keys: frozenset[str]) -> Unit | None:
        """The unit a count of `usage_key` is priced at, given the price keys a model has.

        The most specific priced ancestor (or the unit itself). genai-prices' data rules require a
        model that prices two overlapping units to price their join too, so the most specific one
        is unique; on a tie we take the first in registry order.
        """
        unit = self.by_usage_key().get(usage_key)
        if unit is None:
            return None
        best: Unit | None = None
        for candidate in self.units:
            if (candidate.price_key in priced_keys and candidate.is_ancestor_of(unit)
                    and (best is None or len(candidate.dimensions) > len(best.dimensions))):
                best = candidate
        return best

    def is_input_token(self, usage_key: str) -> bool:
        unit = self.by_usage_key().get(usage_key)
        return unit is not None and unit.family == "tokens" and unit.direction == "input"


@cache
def registry() -> UnitRegistry:
    raw = yaml.safe_load((Path(__file__).with_name("units.yml")).read_text(encoding="utf-8"))
    units = []
    for usage_key, spec in raw.items():
        units.append(
            Unit(
                usage_key=usage_key,
                price_key=spec.get("price_key", usage_key),
                per=int(spec["per"]),
                dimensions=frozenset((k, str(v)) for k, v in spec["dimensions"].items()),
            )
        )
    return UnitRegistry(tuple(units))
