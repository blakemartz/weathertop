"""Source: pydantic/genai-prices v2 data (prices/new_data/v2/data.json), parsed into a Catalog.

The JSON is a list of providers, each with models whose ``prices`` is either one price set or a list of
``{"constraint": {"start_date": ...}, "prices": {...}}`` entries, plus optional ``price_variants``.
Only the providers we're configured for are kept.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from decimal import Decimal
from typing import Any

from .catalog import Catalog, Model, Price, PriceEntry, PriceSet, Provider, Tier, Variant
from .units import registry

log = logging.getLogger(__name__)

SOURCE_ID = "genai-prices"

# Display names for genai-prices' provider ids (merge.SECONDARY_PROVIDER maps our ids to theirs).
PROVIDER_NAMES = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "google": "Google (Gemini API)",
    "github-copilot": "GitHub Copilot",
    "x-ai": "xAI",
    "typesafe": "TypeSafe",
}


def _decimal(value: Any) -> Decimal:
    # str() first: JSON floats like 0.075 must not pick up binary noise.
    return Decimal(str(value))


def _price(value: Any) -> Price:
    if isinstance(value, dict):
        tiers = tuple(sorted((Tier(int(t["start"]), _decimal(t["price"])) for t in value.get("tiers", [])),
                             key=lambda t: t.start))
        return Price(_decimal(value["base"]), tiers)
    return Price(_decimal(value))


def _price_set(raw: dict[str, Any], where: str, unknown: set[str]) -> PriceSet:
    known = registry().by_price_key()
    out: PriceSet = {}
    for key, value in raw.items():
        if value is None:
            continue
        if key not in known:
            unknown.add(f"{where}: {key}")
            continue
        out[key] = _price(value)
    return out


def _start_date(constraint: dict[str, Any] | None) -> tuple[date | None, bool]:
    """(start date, supported). Time-of-day windows (off-peak pricing) aren't modelled."""
    if not constraint:
        return None, True
    if "start_time" in constraint or "end_time" in constraint:
        return None, False
    return date.fromisoformat(constraint["start_date"]), True


def _model(provider_id: str, raw: dict[str, Any], unknown: set[str]) -> Model | None:
    where = f"{provider_id}/{raw['id']}"
    entries: list[PriceEntry] = []
    raw_prices = raw["prices"]
    if isinstance(raw_prices, dict):
        entries.append(PriceEntry(None, _price_set(raw_prices, where, unknown), "unknown", SOURCE_ID))
    else:
        for item in raw_prices:
            start, ok = _start_date(item.get("constraint"))
            if not ok:
                unknown.add(f"{where}: time-of-day price window (skipped)")
                continue
            entries.append(PriceEntry(start, _price_set(item["prices"], where, unknown),
                                      "secondary" if start else "unknown", SOURCE_ID))
    if not entries:
        return None
    variants = []
    for item in raw.get("price_variants") or []:
        start, ok = _start_date(item.get("constraint"))
        if not ok:
            unknown.add(f"{where}: time-of-day variant window (skipped)")
            continue
        variants.append(Variant({k: str(v) for k, v in item["when"].items()},
                                _price_set(item["prices"], where, unknown), start,
                                "secondary" if start else "unknown", SOURCE_ID))
    return Model(
        id=raw["id"],
        provider_id=provider_id,
        name=raw.get("name"),
        description=raw.get("description"),
        context_window=raw.get("context_window"),
        deprecated=bool(raw.get("deprecated", False)),
        price_comments=raw.get("price_comments"),
        match=raw["match"],
        entries=entries,
        variants=variants,
        source=SOURCE_ID,
    )


def parse(body: bytes, providers: list[str]) -> tuple[Catalog, list[str]]:
    """Parse data.json into a Catalog of `providers`. Returns (catalog, warnings)."""
    raw = json.loads(body)
    unknown: set[str] = set()
    out: dict[str, Provider] = {}
    by_id = {p["id"]: p for p in raw}
    for pid in providers:
        rp = by_id.get(pid)
        if rp is None:
            unknown.add(f"provider {pid!r} not in genai-prices")
            continue
        models = [m for m in (_model(pid, rm, unknown) for rm in rp.get("models", [])) if m is not None]
        out[pid] = Provider(
            id=pid,
            name=PROVIDER_NAMES.get(pid, rp.get("name", pid)),
            pricing_urls=list(rp.get("pricing_urls") or []),
            models=models,
        )
    warnings = sorted(unknown)
    for w in warnings:
        log.warning("genai-prices: %s", w)
    return Catalog(out), warnings
