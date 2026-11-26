"""The domain model: providers, models, their dated prices and price variants.

Storage-agnostic. A Catalog is built in memory from the providers' own pricing sources (the primary_*.py
collectors), with genai-prices' dated history filling in before our primary coverage starts (merge.py).

Price semantics follow genai-prices, so its history can be served as-is:
- A model has one or more *price entries*. An entry without a start date is the earliest known price; one
  with ``start_date`` applies from that UTC day on. The last entry that has started wins.
- *Variants* (batch, flex, priority...) override individual prices when the request matches their ``when``
  (``{"processing": "batch"}``), each from its own start date. Earlier variants win per price key.
- A *tiered* price switches the whole request to the tier's rate once total input tokens exceed ``start``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

PriceSet = dict[str, "Price"]  # price_key ("input_mtok") -> Price


@dataclass(frozen=True)
class Tier:
    start: int  # applies when total input tokens > start
    price: Decimal


@dataclass(frozen=True)
class Price:
    base: Decimal
    tiers: tuple[Tier, ...] = ()

    def at(self, total_input_tokens: int) -> tuple[Decimal, Tier | None]:
        for tier in reversed(self.tiers):
            if total_input_tokens > tier.start:
                return tier.price, tier
        return self.base, None


# How an entry's start date is known (RateVersion.basis):
#   published  the provider states it (a scheduled change, "starting January 1, 2027")
#   observed   first seen in a dated copy of the primary source (a git commit, an archived page): in effect
#              at least since then, maybe earlier
#   secondary  from genai-prices' history, not a primary source
#   unknown    current price with no known start (the earliest entry)
BASES = ("published", "observed", "secondary", "unknown")


@dataclass(frozen=True)
class PriceEntry:
    start_date: date | None
    prices: PriceSet
    basis: str = "unknown"
    source: str | None = None  # collector / source id the entry came from


@dataclass(frozen=True)
class Variant:
    when: dict[str, str]
    prices: PriceSet
    start_date: date | None
    basis: str = "unknown"
    source: str | None = None
    end_date: date | None = None  # exclusive; set when merging secondary history before primary coverage


@dataclass(frozen=True)
class RateVersion:
    """The model's complete rate card over [effective_from, effective_to): standard prices and variants."""

    effective_from: date | None  # None: earliest known price, start not recorded upstream
    effective_to: date | None  # exclusive; None: open-ended
    prices: PriceSet
    variants: tuple[tuple[dict[str, str], PriceSet], ...]
    basis: str = "unknown"  # how effective_from is known (BASES)
    source: str | None = None

    def status(self, today: date) -> str:
        if self.effective_from is not None and self.effective_from > today:
            return "scheduled"
        if self.effective_to is not None and self.effective_to <= today:
            return "superseded"
        return "current"


# ---- model matching ------------------------------------------------------------------------------
# A usage record's model reference ("anthropic/claude-opus-4-6-20260301", "claude-opus-4-6@20260301",
# "publishers/google/models/gemini-3.5-flash") is reduced to a canonical id and compared with each model's
# id and aliases. genai-prices' `match` clauses, where a model has them, are a further fallback.

_COMPACT_DATE = re.compile(r"(-)(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?=-|:|$)")
_DATE_SUFFIX = re.compile(r"-(20\d{2})-?(0[1-9]|1[0-2])-?(0[1-9]|[12]\d|3[01])$")


def plain_ref(ref: str) -> str:
    """'publishers/anthropic/models/claude-opus-4-6@20260301' -> 'claude-opus-4-6' (path and @version off)."""
    ref = ref.strip().lower().rsplit("/", 1)[-1]
    ref = ref.split("@", 1)[0]
    return re.sub(r"\s+", "-", ref)


def canonical_ref(ref: str) -> str:
    """plain_ref without a trailing snapshot date: 'gpt-4o-2024-08-06' -> 'gpt-4o'."""
    return _DATE_SUFFIX.sub("", plain_ref(ref))


def _clause_matches(clause: dict[str, Any], ref: str) -> bool:
    (kind, value), = clause.items()
    if kind == "equals":
        return ref == value
    if kind == "starts_with":
        return ref.startswith(value)
    if kind == "ends_with":
        return ref.endswith(value)
    if kind == "contains":
        return value in ref
    if kind == "regex":
        return re.search(value, ref) is not None
    if kind == "or":
        return any(_clause_matches(c, ref) for c in value)
    if kind == "and":
        return all(_clause_matches(c, ref) for c in value)
    raise ValueError(f"unknown match clause {kind!r}")


def normalize_compact_date(ref: str) -> str:
    """``gpt-5.2-20251211`` -> ``gpt-5.2-2025-12-11`` (as genai-prices does, as a fallback)."""

    def repl(m: re.Match[str]) -> str:
        y, mo, d = int(m.group(2)), int(m.group(3)), int(m.group(4))
        try:
            date(y, mo, d)
        except ValueError:
            return m.group(0)
        return f"-{y:04d}-{mo:02d}-{d:02d}"

    return _COMPACT_DATE.sub(repl, ref)


# ---- models and providers ------------------------------------------------------------------------


@dataclass
class Model:
    id: str
    provider_id: str
    name: str | None
    description: str | None
    context_window: int | None
    deprecated: bool
    price_comments: str | None
    match: dict[str, Any] | None  # genai-prices' match clause, when known
    entries: list[PriceEntry]
    variants: list[Variant] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)  # other ids for this model (canonicalised on match)
    source: str | None = None  # the collector that produced the current price
    source_url: str | None = None
    retires_on: date | None = None
    notes: list[str] = field(default_factory=list)  # footnotes, promotions, caveats from the source
    _versions: list[RateVersion] | None = field(default=None, repr=False, compare=False)

    def names(self) -> set[str]:
        return {plain_ref(self.id), *(plain_ref(a) for a in self.aliases)}

    def matches(self, ref: str) -> bool:
        return self.match is not None and _clause_matches(self.match, ref.lower())

    def prices_at(self, day: date, context: dict[str, str] | None = None) -> PriceSet:
        standard = self.entries[0].prices
        for entry in reversed(self.entries):
            if entry.start_date is None or entry.start_date <= day:
                standard = entry.prices
                break
        if not context:
            return dict(standard)
        resolved = dict(standard)
        overridden: set[str] = set()
        for variant in self.variants:
            if variant.start_date is not None and variant.start_date > day:
                continue
            if variant.end_date is not None and day >= variant.end_date:
                continue
            if not all(context.get(k) == v for k, v in variant.when.items()):
                continue
            for key, price in variant.prices.items():
                if key not in overridden:
                    resolved[key] = price
                    overridden.add(key)
        return resolved

    def variant_contexts(self) -> list[dict[str, str]]:
        seen: list[dict[str, str]] = []
        for v in self.variants:
            if v.when not in seen:
                seen.append(dict(v.when))
        return seen

    def versions(self) -> list[RateVersion]:
        """Every distinct rate card over time, oldest first, including scheduled (future) ones."""
        if self._versions is None:
            self._versions = self._build_versions()
        return self._versions

    def _build_versions(self) -> list[RateVersion]:
        boundaries = sorted(
            {e.start_date for e in self.entries if e.start_date}
            | {v.start_date for v in self.variants if v.start_date}
            | {v.end_date for v in self.variants if v.end_date}
        )
        starts: list[date | None] = [None, *boundaries]
        contexts = self.variant_contexts()
        cards: list[tuple[date | None, PriceSet, tuple[tuple[dict[str, str], PriceSet], ...], PriceEntry]] = []
        for start in starts:
            day = start or date.min
            prices = self.prices_at(day)
            variants = []
            for ctx in contexts:
                resolved = self.prices_at(day, ctx)
                if resolved != prices:
                    variants.append((ctx, {k: p for k, p in resolved.items() if prices.get(k) != p}))
            card = (start, prices, tuple(variants), self.entry_at(day))
            if cards and cards[-1][1] == card[1] and cards[-1][2] == card[2]:
                continue  # nothing changed at this boundary
            cards.append(card)
        out = []
        for i, (start, prices, variants, entry) in enumerate(cards):
            end = cards[i + 1][0] if i + 1 < len(cards) else None
            basis, source = self._change_basis(start, entry)
            out.append(RateVersion(start, end, prices, variants, basis, source))
        return out

    def _change_basis(self, start: date | None, entry: PriceEntry) -> tuple[str, str | None]:
        """How the change at `start` is known: from the price entry or variant that starts then."""
        if start is None:
            return entry.basis if entry.start_date is None else "unknown", entry.source
        for e in self.entries:
            if e.start_date == start:
                return e.basis, e.source
        for v in self.variants:
            if v.start_date == start:
                return v.basis, v.source
        return "unknown", entry.source

    def entry_at(self, day: date) -> PriceEntry:
        for entry in reversed(self.entries):
            if entry.start_date is None or entry.start_date <= day:
                return entry
        return self.entries[0]

    def version_at(self, day: date) -> RateVersion:
        versions = self.versions()
        for v in reversed(versions):
            if v.effective_from is None or v.effective_from <= day:
                return v
        return versions[0]


@dataclass
class Provider:
    id: str
    name: str
    pricing_urls: list[str]
    models: list[Model]

    def find_model(self, ref: str) -> Model | None:
        return self.match_model(ref)[0]

    def match_model(self, ref: str, *, loose: bool = True) -> tuple[Model | None, str | None]:
        """(model, how): "exact" (id or alias), "rule" (genai-prices' match clause), or "date-stripped" (the
        ref minus its snapshot date equals a model id: a guess, since snapshots can be priced differently;
        only when `loose`)."""
        plain = plain_ref(ref)
        for model in self.models:
            if plain in model.names():
                return model, "exact"
        model = self._match_rules(ref)
        if model is not None:
            return model, "rule"
        if loose:
            canon = canonical_ref(ref)
            if canon != plain:
                for model in self.models:
                    if canon in model.names():
                        return model, "date-stripped"
        return None, None

    def _match_rules(self, ref: str) -> Model | None:
        ref = ref.lower()
        # genai-prices' match clauses, on the full ref and its last path part.
        candidates = [ref, ref.rsplit("/", 1)[-1].split("@", 1)[0]]
        for candidate in dict.fromkeys(candidates):
            for model in self.models:
                if model.matches(candidate):
                    return model
            normalized = normalize_compact_date(candidate)
            if normalized != candidate:
                for model in self.models:
                    if model.matches(normalized):
                        return model
        return None

    def model_by_id(self, model_id: str) -> Model | None:
        return next((m for m in self.models if m.id == model_id), None)


@dataclass
class Catalog:
    providers: dict[str, Provider]
