"""Settings from the environment (WEATHERTOP_*). In a cluster the ConfigMap `weathertop-settings` sets them."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

GENAI_PRICES_URL = "https://raw.githubusercontent.com/pydantic/genai-prices/main/prices/new_data/v2/data.json"
LITELLM_URL = "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"


def _list(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


@dataclass(frozen=True)
class Settings:
    providers: list[str] = field(default_factory=lambda: [
        "openai", "anthropic", "google", "google-vertex", "github-copilot", "devin", "xai", "typesafe",
        "tavily"])
    collectors: list[str] | None = None  # primary collector ids to run; None: all (repo.PRIMARY_MODULES)
    genai_prices_url: str = GENAI_PRICES_URL  # secondary: history backfill, fallback, cross-check; "" disables
    litellm_url: str = LITELLM_URL  # cross-check only; "" disables
    secondary_fallback: bool = True  # serve genai-prices for a provider whose primary source hasn't loaded
    refresh_seconds: int = 3600
    retry_seconds: int = 60  # after a failed fetch
    http_timeout: float = 30.0
    ca_bundle: str | None = None  # CA bundle for egress TLS (behind a TLS-inspecting proxy)
    user_agent: str = "weathertop/0"  # sent to every source; a deployment can add its contact address
    max_estimate_items: int = 5000
    show_store_url: bool = False  # /v1/sources names the database (without its password); off on a public server
    refresh_on_start: bool = True  # tests turn it off and load sources themselves
    # The store (store.py): postgresql+psycopg://user:password@host/db, from the Secret
    # weathertop-db in-cluster. None: history and changes are kept in memory, from the process's start.
    database_url: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls) -> Settings:
        e = os.environ
        d = cls()
        return cls(
            providers=_list(e["WEATHERTOP_PROVIDERS"]) if e.get("WEATHERTOP_PROVIDERS") else d.providers,
            collectors=_list(e["WEATHERTOP_COLLECTORS"]) if e.get("WEATHERTOP_COLLECTORS") else None,
            genai_prices_url=e.get("WEATHERTOP_GENAI_PRICES_URL", d.genai_prices_url),
            litellm_url=e.get("WEATHERTOP_LITELLM_URL", d.litellm_url),
            secondary_fallback=e.get("WEATHERTOP_SECONDARY_FALLBACK", "true").lower() in ("1", "true", "yes"),
            refresh_seconds=int(e.get("WEATHERTOP_REFRESH_SECONDS", d.refresh_seconds)),
            retry_seconds=int(e.get("WEATHERTOP_RETRY_SECONDS", d.retry_seconds)),
            http_timeout=float(e.get("WEATHERTOP_HTTP_TIMEOUT", d.http_timeout)),
            ca_bundle=e.get("WEATHERTOP_CA_BUNDLE") or None,
            user_agent=e.get("WEATHERTOP_USER_AGENT") or d.user_agent,
            max_estimate_items=int(e.get("WEATHERTOP_MAX_ESTIMATE_ITEMS", d.max_estimate_items)),
            show_store_url=e.get("WEATHERTOP_SHOW_STORE_URL", "false").lower() in ("1", "true", "yes"),
            database_url=e.get("WEATHERTOP_DATABASE_URL") or None,
        )
