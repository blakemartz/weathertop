"""Primary-source collectors: each reads one provider's own published prices.

A collector fetches its documents through `Fetch` (conditional GETs and caching are the caller's business) and
returns models (catalog.Model, with PriceEntry/Variant basis and source set). Parsing lives in pure
functions that take bytes, so tests run them on fixtures without a network.

Conventions every collector follows:
- Prices are Decimal, parsed from text (never via float), in the unit's own terms: per 1M tokens for *_mtok,
  per 1,000 for *_kcount (units.yml).
- The current price is an entry with start_date None and basis "unknown" unless the source states when it
  started. A price the source announces for a later date ("$1.50 starting January 1, 2027") is a further entry
  with that start_date and basis "published". Dated copies (git history, archives) give basis "observed".
- Variants use these `when` keys (document any new one here):
    processing: batch               batch APIs
    service_tier: flex | fast | ultrafast | priority   OpenAI tiers, Gemini Flex/Priority, xAI Priority
    speed: fast                     Anthropic fast mode
    region: regional                a regional / data-residency endpoint, priced above global
                                    (Vertex non-global, Anthropic US-only inference, OpenAI data residency,
                                    xAI's US endpoint, TypeSafe's US-only endpoint)
    plan: enterprise                Devin enterprise per-token rates
- A tier ({base, tiers:[{start, price}]}) switches the WHOLE request to the tier price once its input tokens
  exceed `start` (Anthropic, Gemini, OpenAI and xAI long context all work this way). A source's "over N" or
  "> N" is start N; an inclusive "≥ N" (a prompt that reaches N) is start N - 1, as genai-prices writes it.
- model.id is the provider's API model id (lowercase); aliases carry other ids usage may use (dated snapshot
  ids, Vertex ids). Display names go in model.name.
- Anything the source says that we can't represent goes in model.notes or the result's warnings, never
  silently dropped.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol

from .catalog import Model

# fetch(url) -> body. Raises on HTTP errors; the caller caches and does conditional GETs.
Fetch = Callable[[str], Awaitable[bytes]]


class CollectError(Exception):
    """The source could not be parsed as expected (layout changed, a table missing). The last good result stays."""


@dataclass
class CollectResult:
    models: list[Model] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class Collector(Protocol):
    id: str  # "anthropic-docs"
    provider_id: str  # the provider the models belong to
    urls: list[str]  # what it reads, for GET /v1/sources
    min_models: int  # fewer parsed models than this means the layout changed: reject the result

    async def collect(self, fetch: Fetch) -> CollectResult: ...
