"""Cross-checks and the drift report (GET /v1/drift).

The service serves the providers' own published prices (primary collectors). The secondary sources are
compared against them, live, to show where the community datasets disagree with the providers:

- **genai-prices** (pydantic/genai-prices v2): also the history before primary coverage and the fallback.
- **LiteLLM** ``model_prices_and_context_window.json``: per-token USD floats, keyed by model name, with
  ``litellm_provider``. The price map most gateways ship with.

Each external entry is mapped to one of our models with our model matching, then its current base (and
long-context tier) prices are compared.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from .catalog import Catalog

LITELLM = "litellm"

# litellm_provider -> our provider id
LITELLM_PROVIDERS = {
    "openai": "openai",
    "anthropic": "anthropic",
    "gemini": "google",
    "vertex_ai-language-models": "google-vertex",
    "vertex_ai-anthropic_models": "google-vertex",
    "xai": "xai",
    "typesafe": "typesafe",
}
# Entry modes priced per token (TypeSafe's Jev is "evaluation"); image, audio and the rest are skipped.
LITELLM_MODES = (None, "chat", "responses", "completion", "evaluation")
# LiteLLM per-token field -> our price key
LITELLM_FIELDS = {
    "input_cost_per_token": "input_mtok",
    "output_cost_per_token": "output_mtok",
    "cache_read_input_token_cost": "cache_read_mtok",
    "cache_creation_input_token_cost": "cache_write_mtok",
    "cache_creation_input_token_cost_above_1hr": "cache_write_1h_mtok",
}
@dataclass(frozen=True)
class ExternalPrice:
    source: str
    provider_id: str
    external_id: str  # the source's own name for the model
    price_key: str
    above_input_tokens: int | None  # None: base price; else the long-context tier starting there
    price: Decimal  # USD per 1M tokens


@dataclass(frozen=True)
class Disagreement:
    kind: str  # "different": both have a price; "missing": the source prices it, our primary source doesn't
    provider_id: str
    model_id: str
    price_key: str
    above_input_tokens: int | None
    ours: Decimal | None
    source: str
    external_id: str
    theirs: Decimal


@dataclass
class DriftReport:
    disagreements: list[Disagreement]
    compared: dict[str, int]  # source -> prices compared
    unmatched: dict[str, list[str]]  # source -> external models we have no model for


def parse_litellm(body: bytes) -> list[ExternalPrice]:
    raw: dict[str, Any] = json.loads(body)
    out = []
    for key, entry in raw.items():
        if not isinstance(entry, dict) or entry.get("mode") not in LITELLM_MODES:
            continue
        pid = LITELLM_PROVIDERS.get(entry.get("litellm_provider", ""))
        if pid is None:
            continue
        for field_name, price_key in LITELLM_FIELDS.items():
            value = entry.get(field_name)
            if isinstance(value, (int, float)):
                out.append(ExternalPrice(LITELLM, pid, key, price_key, None,
                                         Decimal(str(value)) * 1_000_000))
    return out


def from_catalog(catalog: Catalog, source: str, provider_map: dict[str, str], today: date) -> list[ExternalPrice]:
    """A secondary catalog's current prices as external prices; provider_map: our id -> its id."""
    out = []
    for our_id, their_id in provider_map.items():
        provider = catalog.providers.get(their_id)
        if provider is None:
            continue
        for model in provider.models:
            for key, price in model.prices_at(today).items():
                out.append(ExternalPrice(source, our_id, model.id, key, None, price.base))
                for tier in price.tiers:
                    out.append(ExternalPrice(source, our_id, model.id, key, tier.start, tier.price))
    return out


def drift(catalog: Catalog, external: list[ExternalPrice], today: date) -> DriftReport:
    disagreements: list[Disagreement] = []
    compared: dict[str, int] = {}
    unmatched: dict[str, set[str]] = {}
    match_cache: dict[tuple[str, str], str | None] = {}
    for ext in external:
        provider = catalog.providers.get(ext.provider_id)
        if provider is None:
            continue
        cache_key = (ext.provider_id, ext.external_id)
        if cache_key not in match_cache:
            model, _ = provider.match_model(cache_key[1], loose=False)
            match_cache[cache_key] = model.id if model else None
        model_id = match_cache[cache_key]
        if model_id is None:
            unmatched.setdefault(ext.source, set()).add(f"{ext.provider_id}:{ext.external_id}")
            continue
        model = provider.model_by_id(model_id)
        assert model is not None
        ours_price = model.prices_at(today).get(ext.price_key)
        if ours_price is None:
            ours: Decimal | None = None
        elif ext.above_input_tokens is None:
            ours = ours_price.base
        else:
            ours, _ = ours_price.at(ext.above_input_tokens + 1)
        compared[ext.source] = compared.get(ext.source, 0) + 1
        if ours is None:
            if ext.price == 0:
                continue  # no price on either side
            kind = "missing"
        elif abs(ours - ext.price) < Decimal("1e-9"):
            continue  # equal (up to float noise in the source)
        else:
            kind = "different"
        disagreements.append(Disagreement(kind, ext.provider_id, model_id, ext.price_key, ext.above_input_tokens,
                                          ours, ext.source, ext.external_id, ext.price))
    return DriftReport(
        disagreements=disagreements,
        compared=compared,
        unmatched={k: sorted(v) for k, v in unmatched.items()},
    )
