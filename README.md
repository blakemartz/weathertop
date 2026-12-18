<h1>
  <img alt="Weathertop" src="docs/images/logo.svg" width="322" height="56">
</h1>

[![CI](https://github.com/blakemartz/weathertop/actions/workflows/ci.yml/badge.svg)](https://github.com/blakemartz/weathertop/actions/workflows/ci.yml)

**AI prices, straight from the source.**

Pricing pages only show today's prices. Weathertop reads each AI provider's own pricing pages every hour and
keeps every price it sees, with the date it took effect. So you can ask what a model costs today, what it cost
on an earlier day, and what a month of usage came to at the rates of each day it happened.

- **Current prices** for 8 providers, read from their own pages
- **Price history**, with when each price started and how that date is known
- **Cost estimates** for batches of usage records, each at its own day's rates
- **A change feed**, and prices the providers have announced for later dates
- **A free public API**, no key needed, and a web UI built on it

## Try it

The public instance is **[weathertop.info](https://weathertop.info)**. Ask it for a model's prices:

```sh
curl -s 'https://weathertop.info/v1/rates?provider=anthropic&model=claude-opus-4-6'
```

Or run your own with Docker (the API, the web UI and Postgres):

```sh
docker compose up -d --build     # then open http://localhost:8090
```

You can also run the published image, `ghcr.io/blakemartz/weathertop` (amd64 and arm64), without building;
[docs/deployment.md](docs/deployment.md) explains how.

## Use it from an AI agent

The API comes with an [agent skill](skills/weathertop/SKILL.md): one Markdown page that teaches an agent what to
call, the rules for money and dates, and what each error means. Install it in Claude Code, Codex, Cursor and
other agents with the [`skills`](https://github.com/vercel-labs/skills) CLI:

```sh
npx skills add blakemartz/weathertop
```

Or copy it from [weathertop.info/learn/agents](https://weathertop.info/learn/agents) and paste it into a chat.
Every deployment serves it at `/skill.md`, pointing at itself, and an index for agents at `/llms.txt`.

## Providers

| Provider | Id | Read from |
|---|---|---|
| OpenAI | `openai` | developers.openai.com: pricing and deprecations |
| Anthropic | `anthropic` | platform.claude.com: pricing and model deprecations |
| Google Gemini API | `google` | aistudio.google.com: pricing, including announced price changes |
| Google Vertex AI, Gemini and Claude | `google-vertex` | cloud.google.com: Model Garden pricing |
| GitHub Copilot | `github-copilot` | GitHub's docs repository, with its git history from 2026-04-27 |
| Devin | `devin` | docs.devin.ai: billing and models (self-serve and Enterprise rates) |
| xAI | `xai` | docs.x.ai: models and pricing |
| TypeSafe | `typesafe` | docs.typesafe.ai: models |
| Tavily | `tavily` | docs.tavily.com: API credits (a price per credit) |

## How it works

- **Each provider has a collector** that reads its pricing pages every hour. If a page changes in a way the
  collector doesn't recognise, it keeps the last good prices and reports the error at `/v1/sources` rather
  than guess.
- **Every new result is stored** in Postgres, with the pages it came from. A model's history is built from
  those results, so it grows from the day each price was first seen. Restarts lose nothing.
- **Every price says where it came from and how its start date is known**: `published` (the provider states
  it), `observed` (the day Weathertop first saw it), or `secondary`.
- **Older history** comes from [pydantic/genai-prices](https://github.com/pydantic/genai-prices), which also fills
  in for a provider whose own pages haven't loaded yet. genai-prices and LiteLLM are cross-checked against the
  providers' own prices (`/v1/drift`).

The design and its rules are in [docs/design.md](docs/design.md), the UI in [docs/ui.md](docs/ui.md), and
deploying in [docs/deployment.md](docs/deployment.md).

## The web UI

At `/` on the same host as the API (locally: http://localhost:8090), unauthenticated:
- **Explore** (dashboards): Rates on any date, a model's price history, Compare, Estimate (one workload, or a CSV batch of usage records), Changes, and Sources (health, the store, drift).
- **Learn** (developer portal): Get started, Concepts, guides, Errors, and the API reference with "Try it".
- **Every view shows its API call** as curl, Python and TypeScript. The UI uses nothing but the public API.

## API

The full contract is in [`api/openapi.yaml`](api/openapi.yaml), generated from the app. Interactive docs are at `/docs`.

| Endpoint | Returns |
|---|---|
| `GET /v1/providers` | Providers, their sources, and whether they're on `fallback` |
| `GET /v1/providers/{provider}/models` | A provider's models |
| `GET /v1/rates?provider=&model=&as_of=YYYY-MM-DD` | Rate cards in effect on a day (default today). `model` takes any id the model matches, e.g. dated snapshots like `gpt-4o-2024-08-06`. |
| `GET /v1/providers/{provider}/models/{model}/history` | Every rate version, oldest first: `superseded`, `current`, `scheduled` |
| `POST /v1/estimates` | Cost of usage records (a batch per call) at the rates of each record's date |
| `GET /v1/dimensions` | The usage buckets (`input_tokens`, `cache_read_tokens`, ...) and their units |
| `GET /v1/drift` | Where genai-prices or LiteLLM disagree with the providers' own prices, models they price that the providers don't list, and the inconsistencies collectors found in the providers' pages |
| `GET /v1/changes?after=&since=&provider=&model=&kind=` | What changed on the providers' official pricing pages, oldest first: `price_changed`, `model_added`, `model_removed`, `scheduled_added`, `scheduled_removed`, each with its prices before and after. Page with `after` (the last `id` seen). |
| `GET /v1/scheduled?provider=` | Prices the providers have announced for a later date, soonest first, with the version before and after |
| `GET /v1/sources` | Each source (primary collectors, secondaries): URL, last fetch, last error, warnings; and the store's state |

**Response format:**
- Prices are decimal strings in USD per `per` units: `"price": "5", "per": 1000000` means $5 per 1M tokens.
- Errors are `application/problem+json`, with a stable `code`.

### Estimating the cost of usage

```sh
curl -s localhost:8090/v1/estimates -H 'content-type: application/json' -d '{"items": [
  {"id": "row-1", "provider": "anthropic", "model": "claude-opus-4-6", "timestamp": "2026-02-01T10:00:00Z",
   "usage": {"input_tokens": 250000, "output_tokens": 1000}},
  {"id": "row-2", "provider": "google", "model": "gemini-3.1-flash-lite", "timestamp": "2026-11-01",
   "usage": {"input_tokens": 100000, "cache_read_tokens": 20000, "output_tokens": 800},
   "price_context": {"processing": "batch"}}
]}'
```

**Usage buckets are disjoint:** each token is counted in exactly one bucket, the most specific one that applies.
- **Anthropic** usage is already disjoint:
  - `input_tokens` → `input_tokens`
  - `cache_read_input_tokens` → `cache_read_tokens`
  - `cache_creation.ephemeral_5m_input_tokens` → `cache_write_tokens`
  - `cache_creation.ephemeral_1h_input_tokens` → `cache_write_1h_tokens`
- **OpenAI** and **xAI** include cached tokens in their `input_tokens`:
  - send `input_tokens − cached_tokens` as `input_tokens`
  - send `cached_tokens` as `cache_read_tokens`
- **`price_context`** selects price variants:
  - `{"processing": "batch"}`
  - `{"service_tier": "flex" | "fast" | "ultrafast" | "priority"}`
  - `{"speed": "fast"}` (Anthropic fast mode)
  - `{"region": "regional"}` (Vertex non-global endpoints, Anthropic US-only inference, xAI's US endpoint,
    TypeSafe's US-only endpoint)
  - `{"plan": "enterprise"}` (Devin)

  Keys combine.
- **Claude through Vertex** is `provider: "google-vertex"`. Model ids like `publishers/anthropic/models/claude-opus-4-6@20260301` match `claude-opus-4-6`.

  If the model has no such price on that date, the item says so in `warnings` and standard rates are used.
- **Long-context tiers** switch the whole request to the higher rate once its total input tokens pass the threshold. Total input is the sum of the input buckets, or `context_tokens` if you send it.

**What each item returns:**
- `lines`: the price that applied to each bucket, and whether a long-context tier did.
- `unpriced`: usage this model has no price for. It is left out of `total`; we never price it silently at zero.
- The rate version used.
- An `error`, if the model is unknown. One bad row doesn't fail the batch.

## Run it

**With Docker Compose** (the API, the UI and Postgres on one machine):

```sh
docker compose up -d --build     # then open http://localhost:8090
```

**On a public server** (HTTPS, rate limits, daily backups): set `WEATHERTOP_DOMAIN` and `POSTGRES_PASSWORD` in
`.env`, then `docker compose --profile public up -d --build` ([docs/deployment.md](docs/deployment.md#a-public-server)).

**For development** you need Docker and [uv](https://docs.astral.sh/uv/); `start` also needs `kind` on your `PATH`. kubectl v1.30.14 and Node v24 are downloaded on first use (`scripts/tools.sh`).

```sh
cp .env.example .env        # optional: settings, mirrors, a CA bundle
scripts/run.sh dev          # the API on this machine, live sources: http://localhost:8090/v1/providers
scripts/run.sh ui-dev       # the API (:8000) and the UI with reload: http://localhost:5173
scripts/run.sh test         # offline suite (fixtures); `test live` fetches the real sources
scripts/run.sh start        # Kind cluster weathertop: the UI and the API at http://localhost:8090
```

| Command | Does |
|---|---|
| `dev` | Run the API locally against the live sources |
| `test [offline\|live\|all]` | pytest. The offline suite includes the genai-prices oracle and the contract checks; the store tests run on SQLite. |
| `test --postgres` | The offline suite, with the store tests also on a throwaway Postgres container (the cluster's image) |
| `lint` | ruff |
| `openapi` | Regenerate `api/openapi.yaml` (the tests fail if it's stale) |
| `fixtures` | Refresh the secondary fixtures (`tests/fixtures/*.json`). Primary fixtures are per collector (`tests/fixtures/primary/*/README.md`). |
| `lock` | Re-lock `src/runtime/requirements.lock` |
| `ui-dev` / `ui-test` / `ui-lint` | The UI with reload against a local API / Vitest / eslint, tsc, and its API types match `api/openapi.yaml` |
| `ui-api` / `ui-build` | Regenerate the UI's API types / build the UI (`ui/dist`) |
| `image` | Build the image (`Dockerfile`) |
| `start` / `stop` / `down` | Kind: build the image, deploy and port-forward / stop the port-forward / delete the cluster |
| `status` / `logs [api\|ui\|postgres] [-f]` / `smoke [URL]` | Pods and sources / a log / smoke test (the API through the UI, and the UI itself) |

**A real cluster:** `scripts/deploy.sh <site-dir> check | image | render | apply | status | logs | smoke | down`. A site directory is one cluster's own configuration (its Ingress, storage, settings, colours, and where its images come from); [`sites/example`](sites/example) is the template, and [docs/deployment.md](docs/deployment.md) the guide. `apply` and `down` ask you to type the site's name first.

## How it's deployed

- **One image** (`Dockerfile`) holds the API, the UI server and the built web app. Its packages are installed
  with hashes from `src/runtime/requirements.lock`.
- **Docker Compose** runs it on one machine with its own Postgres; the `public` profile adds HTTPS, rate limits
  and backups.
- **Kubernetes:** `k8s/` is a Kustomize base (the API, the UI and a Postgres StatefulSet), and a site directory
  is one cluster's overlay.
- **Nothing is tied to one network.** Every default is public. Base images, package mirrors, a CA bundle for a
  TLS-inspecting proxy, an image-registry allowlist and the UI's colours are all settings.

[docs/deployment.md](docs/deployment.md) covers all of it.

## Layout

| Path | What |
|---|---|
| `src/weathertop/` | `primary_*.py`: the collectors, one per provider source; `collector.py` is their interface and conventions. `merge.py`: primary prices plus secondary history. `repo.py`: `RateRepository` and the repository (collecting, snapshots, the store's write-behind). `history.py`: history from snapshots, and the change feed. `serialize.py`: collector results as canonical JSON. `store.py`, `migrations.py`: the database (SQLAlchemy Core; numbered migration steps). `ui.py`: the UI server. `api.py`: routes and problem+json. `catalog.py`: models, dated prices, versions, matching. `pricing.py`: estimates. `genai_prices.py`, `crosscheck.py`: secondaries and drift. `parsing.py`: markdown and HTML tables, money. `sources.py`: conditional GETs and the document cache. `units.py` + `units.yml`: genai-prices' unit registry plus our additions. |
| `Dockerfile`, `compose.yaml`, `deploy/`, `src/runtime/` | The image; Compose, with its public edge (`deploy/caddy`) and backups (`deploy/backup`); the runtime requirements and their lock |
| `k8s/`, `overlays/kind`, `sites/example` | The Kustomize base (namespace, API, UI, Postgres, settings) and its egress CA component; the Kind overlay; the template for a real cluster's site |
| `scripts/` | `run.sh` (local and Kind), `deploy.sh` (a real cluster), `lib.sh`, `tools.sh`, `fixtures.py` |
| `api/openapi.yaml` | The contract, generated |
| `tests/` | Offline suite on `tests/fixtures/`. `test_primary_*.py` cover each collector; `test_integration.py` runs all of them through the API; `test_oracle.py` checks our engine against genai-prices' calculator. `test_serialize.py`, `test_history.py`, `test_store.py`: snapshots, history and the store. `test_ui.py`, `test_ui_examples.py`: the UI server and the docs' samples. |
| `ui/` | The web UI (Vite, React, shadcn/ui, TanStack Query, Recharts). `src/api/`: the client, generated types, snippets. `src/pages/`: Explore. `src/features/learn/`: Learn and the reference; `examples.json`, the tested samples. |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Report security issues as [SECURITY.md](SECURITY.md) describes, not in
public issues.

## License

Apache-2.0 ([LICENSE](LICENSE)). `src/weathertop/units.yml` comes from [pydantic/genai-prices](https://github.com/pydantic/genai-prices) (MIT; see [NOTICE](NOTICE)).

Weathertop is an independent project, not affiliated with or endorsed by OpenAI, Anthropic, Google, GitHub or
Cognition. Product names are their owners' trademarks. Prices are read from public pages and can be wrong or
late: check a provider's own page before relying on one.
