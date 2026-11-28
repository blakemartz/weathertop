"""Refresh the secondary-source fixtures (tests/fixtures/*.json) from the live sources, trimmed to what the
tests need. Primary-source fixtures (tests/fixtures/primary/) are per collector; see their README.md files.

    uv run python scripts/fixtures.py      (scripts/run.sh fixtures)

The tests pin dates and prices from these files, so refreshing them may need test updates: that is the
point (a reviewed diff of upstream changes). The date fetched is recorded in tests/fixtures/README.md.
"""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from weathertop import crosscheck, merge, settings  # noqa: E402
from weathertop.sources import ssl_context  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
PROVIDERS = set(merge.SECONDARY_PROVIDER.values())


def main() -> None:
    with httpx.Client(timeout=60, follow_redirects=True, verify=ssl_context()) as c:
        gp = c.get(settings.GENAI_PRICES_URL).raise_for_status().json()
        ll = c.get(settings.LITELLM_URL).raise_for_status().json()
    gp = [p for p in gp if p["id"] in PROVIDERS]
    ll = {k: v for k, v in ll.items()
          if isinstance(v, dict) and v.get("litellm_provider") in crosscheck.LITELLM_PROVIDERS}
    (OUT / "genai-prices-v2.json").write_text(json.dumps(gp, indent=1) + "\n")
    (OUT / "litellm.json").write_text(json.dumps(ll, indent=1) + "\n")
    (OUT / "README.md").write_text(
        "# Test fixtures\n\nSnapshots of the live sources, trimmed to our providers, fetched "
        f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC by `scripts/fixtures.py`. Don't edit by hand.\n\n"
        f"- `genai-prices-v2.json`: {settings.GENAI_PRICES_URL} (providers {', '.join(sorted(PROVIDERS))})\n"
        f"- `litellm.json`: {settings.LITELLM_URL} "
        f"(litellm_provider {', '.join(sorted(crosscheck.LITELLM_PROVIDERS))})\n"
    )
    print("fixtures written to", OUT)


if __name__ == "__main__":
    main()
