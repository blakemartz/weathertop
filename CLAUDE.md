# CLAUDE.md

Guidance for Claude Code in this repository.

**What this is:** Weathertop, one API for the current and past list prices of AI providers (OpenAI, Anthropic,
Google Gemini API, Google Vertex AI including Claude on Vertex, GitHub Copilot, Devin, xAI, TypeSafe, Tavily), plus
the cost of usage at the rates of its date, and a web UI on that API.

**Read first:** [docs/design.md](docs/design.md) (the design and its rules), [docs/ui.md](docs/ui.md) (the
UI) and [docs/deployment.md](docs/deployment.md) (running and configuring it).

**Documentation describes the present.** Docs, comments and this file say what the system is and does now.
Don't add dated notes, decision logs, status reports, "previously" or "no longer" remarks, or migration notes
for earlier versions; when something changes, rewrite the text that describes it.

**The repository is site-agnostic.** Every default is public, and one network's registries, proxy, cluster,
hosts and colours are configuration (`.env`, a site directory under `sites/`). Never put a company's name,
internal host, registry or mirror in a tracked file. A checkout can list its own names in `.site-names`
(gitignored), and `tests/test_contract.py` then fails if a tracked file contains one. Notes about a particular
deployment belong in `CLAUDE.local.md` (gitignored).

## How it works

Prices come from each provider's own sources. There's one collector per source (`primary_*.py`, implementing
`collector.Collector`; read the conventions in `collector.py` before writing or changing one). Rates are
served from memory and refreshed on a timer. Every distinct collector result is a snapshot (`serialize.py`),
folded into each model's history (`history.py`). With `WEATHERTOP_DATABASE_URL` the documents, snapshots and
changes are also written to Postgres (`store.py`, `migrations.py`), and the history is rebuilt from there at
startup. Without it the same history is kept in memory.

genai-prices is secondary, in three roles:
- history before primary coverage (`basis: secondary`)
- the per-provider fallback while a primary source hasn't loaded
- a cross-check

LiteLLM is a cross-check only. `merge.py` decides what is served.

`RateRepository` (`repo.py`) is the only way the API reads rates. Serving never waits on the database: if it's
down, the service serves from the live sources and the writes wait (`pending_writes`).

## Commands

`scripts/run.sh` is the entry point (`make` wraps it): `dev`, `test [offline|live|all|--postgres]`, `lint`,
`openapi`, `ui-dev`, `ui-test`, `ui-lint`, `ui-api`, `ui-build`, `image`, `fixtures`, `lock`,
`start|stop|down|status|logs|smoke` (Kind cluster `weathertop`, port 8090).
`docker compose up -d --build` runs the whole thing on one machine; `--profile public` adds HTTPS with rate
limits (Caddy, `deploy/caddy/`) and nightly backups, for a public server.

Single test: `uv run pytest tests/test_api.py::test_history`. The offline suite never touches the network;
tests marked `live` do.

**A real cluster:** `scripts/deploy.sh <site-dir> …` only. `apply` and `down` write to a cluster that may be
shared, so run them only when the user asks. `check` and `render` are read-only.

## Rules

- **Scope:** only per-unit list prices. Subscription and seat plans aren't modelled anywhere (collectors,
  history, API, UI). Devin's `{"plan": "enterprise"}` is a price *variant*.
- **Collectors:**
  - Parse deterministically. Fail loudly with `CollectError` on an unknown layout (a missing table, an unknown
    column), never by guessing. The repository then keeps the last good result.
  - Put what can't be represented in `notes` or `warnings`, never drop it silently.
  - Add a fixture copy of the source with a README giving its URL and date.
  - New modules are found automatically through `repo.PRIMARY_MODULES`.
- **Model ids:** a model's id is the provider's API id.
  - Matching tries, in order: the exact id or an alias; genai-prices' match rules; the id with its snapshot
    date stripped. The last is a guess, and the estimate says so in its warnings.
  - Don't alias OpenAI dated snapshots: they can be priced differently.
- **Pricing semantics are genai-prices':**
  - The last price entry whose `start_date` has passed wins.
  - Variants override per price key, and the first match wins.
  - A tier switches the whole request once total input tokens exceed `start`.
  - Usage is priced at its nearest priced ancestor unit (`units.yml`).

  `tests/test_oracle.py` holds us to this exactly. If it fails after a fixture refresh, find out which side
  changed before you "fix" anything.
- **Usage in `/v1/estimates` is disjoint buckets**, not cumulative counts the way genai-prices' are.
- **Money is `Decimal` end to end**, serialised as strings. Parse JSON floats through `str()`.
- **The image and the manifests:**
  - `Dockerfile` copies `src/weathertop/` and the built UI.
  - A new runtime dependency goes in both `pyproject.toml` and `src/runtime/requirements.in`, then run
    `scripts/run.sh lock`.
  - Every outside reference in the build is an argument with a public default (base images, `PIP_INDEX_URL`,
    `NPM_CONFIG_REGISTRY`, the `egress_ca` build secret). Lockfiles name the public registries.
  - `k8s/` is a base anyone can apply: what only some clusters need is a component (`k8s/components/`) or
    belongs in a site overlay. `sites/example` is the template and must keep working
    (`scripts/deploy.sh sites/example render`).
  - The manifests name plain upstream images; `scripts/lib.sh render` sets the real references (tag or
    digest) and, when `ALLOWED_IMAGE_REGISTRIES` is set, refuses any other registry.
- **The API contract:** `api/openapi.yaml` is generated, so run `scripts/run.sh openapi` after any change to
  the API. Errors are problem+json with a `code` from the `Problem.code` enum (`api.py`).
- **Python TLS:** certifi doesn't trust a TLS-inspecting proxy. Use `sources.ssl_context()`, which uses
  `WEATHERTOP_CA_BUNDLE`, else `$SSL_CERT_FILE`, else the system store.
- **The UI (`ui/`, `src/weathertop/ui.py`):**
  - It calls only the public `/v1` API, through `ui/src/api/client.ts`. If a view needs more data, add a
    documented API endpoint or field, never a UI-only one. Every view keeps its "Show the API call" (`ApiCall`).
  - Contract first: after an API change, run `scripts/run.sh openapi`, then `ui-api`, and commit both.
    `ui-lint` fails if the UI's types are stale.
  - Money is never computed in the browser: prices are shown as the API's strings (`lib/format.ts money`), and
    costs come from `/v1/estimates`. Charts convert to numbers only to draw.
  - The docs' code samples live in `ui/src/features/learn/examples.json`. Each must run on the fixture API
    (`tests/test_ui_examples.py`) and be used by a page.
  - The agent skill (`skills/weathertop/SKILL.md`, served at `/skill.md`) teaches agents the API: update it with
    any API change a caller would notice. `tests/test_skill.py` runs every `curl` in it.
  - No inline scripts, no external fonts, scripts or calls (the CSP in `ui.py`; `ui/scripts/check-dist.mjs`
    checks the build). Node is pinned (`scripts/tools.sh`). Keep heavy libraries in lazy chunks, as Recharts is.
  - Colours are CSS variables (`ui/src/index.css`) with one neutral brand colour. A deployment's own go in its
    `/branding/theme.css` (`WEATHERTOP_UI_BRANDING_DIR`), never in the app.
  - No page scrolls sideways at phone widths (320 px up). A layout `grid` needs explicit columns (`grid-cols-1`,
    `minmax(0, …)`, never a bare `1fr`), or its widest content widens the page. A table that can be wider than a
    phone scrolls in its own box (`Table` does; a plain `<table>` needs `block overflow-x-auto`), and a flex item
    that holds code needs `min-w-0`. Check pages in a browser with a fresh profile.
- **Storage:**
  - Change the schema only by adding a step to `migrations.STEPS`; never edit a released step. Keep the table
    declarations in `store.py` in step (`tests/test_store.py` checks).
  - History is computed from stored snapshots, never edited by hand. A change to the fold (`history.advance`)
    changes the served history of everything already stored, so add a synthetic-sequence test for it.
  - The API Deployment stays at one replica with `Recreate`: the collectors write to the store.
  - `run.sh test --postgres` runs the store tests on a throwaway Postgres too.
  - The database URL holds the password: `.env` or the `weathertop-db` Secret (generated once by
    `lib.sh db_secret`, then kept), never the settings ConfigMap or a log (`store.redact`).
  - A stored history can't be rebuilt. Compose's `backup` service dumps it (`deploy/backup/backup.sh`; restoring
    is in docs/deployment.md); the Kubernetes manifests make no backups.
- **`units.yml`** is vendored from genai-prices (MIT). Re-vendor it only on a genai-prices data-format bump.
