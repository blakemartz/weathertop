"""Builds the served catalog: primary prices first, secondary history only where no primary source reaches.

For each provider:
- **Models come from its primary collectors** (the provider's own pages and files). If none has ever
  succeeded and fallback is on, the provider is served from genai-prices instead and flagged (`fallback`).
- **History before primary coverage comes from genai-prices**, labelled `basis: secondary`:
  - If the primary price has a dated start (Copilot's git history), secondary entries older than that are
    prepended.
  - If the primary price has no start date and genai-prices' price on the day we first observed it agrees
    with it, the start date genai-prices records is used (basis `secondary`), with the older entries before it.
  - If they disagree, the primary price is in effect from the day we first observed it (basis `observed`):
    the day of the first stored snapshot that had the model (history.py), or of the first collection
    when there's no store. Earlier days keep the secondary price, and `/v1/drift` shows the disagreement.
- Primary variants apply from where primary coverage starts; secondary variants end there.
- genai-prices' `match` clause, when its model is the same, becomes a fallback for matching model ids.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date

from .catalog import Catalog, Model, PriceSet, Provider
from .collector import CollectResult

# Our provider id -> genai-prices' provider id (secondary history and fallback).
SECONDARY_PROVIDER = {
    "openai": "openai",
    "anthropic": "anthropic",
    "google": "google",
    "github-copilot": "github-copilot",
    "xai": "x-ai",
    "typesafe": "typesafe",
}

PROVIDER_NAMES = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "google": "Google Gemini API",
    "google-vertex": "Google Vertex AI (Agent Platform)",
    "github-copilot": "GitHub Copilot",
    "devin": "Devin (Cognition)",
    "xai": "xAI",
    "typesafe": "TypeSafe",
    "tavily": "Tavily",
}


@dataclass
class ProviderState:
    """What the API says about where a provider's prices come from."""

    sources: list[str] = field(default_factory=list)  # collectors whose models are served
    fallback: bool = False  # served from genai-prices: no primary source available
    warnings: list[str] = field(default_factory=list)


@dataclass
class Served:
    catalog: Catalog
    state: dict[str, ProviderState]


def _agree(a: PriceSet, b: PriceSet) -> bool:
    common = set(a) & set(b)
    return bool(common) and all(a[k] == b[k] for k in common)


def with_history(model: Model, secondary: Model | None, observed_since: date) -> Model:
    """`model` (a primary source's history, history.py) with genai-prices' history before it. `observed_since`:
    the UTC day the model was first observed."""
    match = model.match if model.match is not None else (secondary.match if secondary else None)
    if secondary is None:
        return replace(model, match=match, _versions=None)
    entries = sorted(model.entries, key=lambda e: e.start_date or date.min)
    first = entries[0]
    if first.start_date is None:
        then = secondary.version_at(observed_since)
        if _agree(then.prices, first.prices):
            start = then.effective_from
            entries[0] = replace(first, start_date=start, basis="secondary" if start else "unknown")
        else:
            start = observed_since
            entries[0] = replace(first, start_date=start, basis="observed")
    else:
        start = first.start_date
    if start is None:
        return replace(model, entries=entries, match=match, _versions=None)
    older = [e for e in secondary.entries if (e.start_date or date.min) < start]
    secondary_variants = [replace(v, end_date=start) for v in secondary.variants if (v.start_date or date.min) < start]
    primary_variants = [replace(v, start_date=v.start_date or start) for v in model.variants]
    return replace(model, entries=older + entries, variants=primary_variants + secondary_variants, match=match,
                   _versions=None)


def build(
    provider_ids: list[str],
    results: dict[str, tuple[str, CollectResult]],  # collector id -> (provider id, last good result)
    secondary: Catalog | None,
    today: date,
    *,
    fallback: bool = True,
    observed_since: dict[str, dict[str, date]] | None = None,  # collector id -> model id -> first observed
) -> Served:
    providers: dict[str, Provider] = {}
    state: dict[str, ProviderState] = {}
    for pid in provider_ids:
        st = state.setdefault(pid, ProviderState())
        sec_provider = secondary.providers.get(SECONDARY_PROVIDER.get(pid, "")) if secondary else None
        models: dict[str, Model] = {}
        since: dict[str, date] = {}
        for cid, (rpid, result) in results.items():
            if rpid != pid:
                continue
            st.sources.append(cid)
            first_seen = (observed_since or {}).get(cid, {})
            for m in result.models:
                if m.id in models:
                    st.warnings.append(f"{cid}: duplicate model {m.id} (kept {models[m.id].source}'s)")
                    continue
                models[m.id] = m
                since[m.id] = first_seen.get(m.id, today)
        if not st.sources:
            if fallback and sec_provider is not None:
                st.fallback = True
                st.sources.append("genai-prices")
                st.warnings.append("no primary source has loaded yet: served from genai-prices")
                providers[pid] = replace(sec_provider, id=pid, name=PROVIDER_NAMES.get(pid, sec_provider.name),
                                         models=[replace(m, provider_id=pid) for m in sec_provider.models])
            continue
        merged = []
        for m in models.values():
            sec_model = sec_provider.find_model(m.id) if sec_provider else None
            merged.append(with_history(m, sec_model, since[m.id]))
        urls = sorted({m.source_url for m in merged if m.source_url})
        providers[pid] = Provider(id=pid, name=PROVIDER_NAMES.get(pid, pid), pricing_urls=urls, models=merged)
    return Served(Catalog(providers), state)
