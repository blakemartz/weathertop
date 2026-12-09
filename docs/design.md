# Weathertop: design

Weathertop is one HTTP API, with a web UI, for the list prices of AI providers: what a model costs today, what
it cost on any past day, what is announced for a future day, and what a usage record costs at the rates of its
date. Every number comes with the source it was read from.

This page describes the design and the rules that hold it together. [ui.md](ui.md) covers the web UI and
[deployment.md](deployment.md) covers running it.

## What it serves

- **Providers:** OpenAI, Anthropic, Google Gemini API (`google`), Google Vertex AI including Claude on Vertex
  (`google-vertex`), GitHub Copilot (`github-copilot`), Devin (`devin`), xAI (`xai`), TypeSafe (`typesafe`)
  and Tavily (`tavily`, web search for agents, priced per API credit).
- **Scope: only per-unit list prices.** Prices per token, per request, per search, per credit and so
  on. Subscription and
  seat plans, contract rates and negotiated discounts are not modelled. Every price is in USD.
- **No authentication.** Everything served is public list-price data.

| Endpoint | Returns |
|---|---|
| `GET /v1/providers`, `GET /v1/providers/{provider}/models` | The catalogue, and where each provider's prices come from |
| `GET /v1/dimensions` | The usage dimensions (billable units) and their units |
| `GET /v1/rates?as_of=` | Rate cards in effect on a date (default today) |
| `GET /v1/providers/{provider}/models/{model}/history` | Every price version of a model, with its dates |
| `POST /v1/estimates` | The cost of usage records, each at the rates of its own date |
| `GET /v1/changes`, `GET /v1/scheduled` | The change feed, and announced prices that haven't started |
| `GET /v1/sources`, `GET /v1/drift` | Each source's health and the store's state; where other datasets disagree |
| `GET /healthz`, `GET /readyz` | Liveness; ready once a catalogue is loaded |

## Data model

The domain model is in `catalog.py` and is independent of storage.

- A **provider** has **models**. A model's id is the provider's API id, in lowercase; `aliases` carry other
  ids that usage data may use, and the display name is separate.
- A model has one or more **price entries**. Each entry is a set of prices keyed by price key (`input_mtok`,
  `cache_read_mtok`, …), with an optional `start_date`. The entry without a start date is the earliest known
  price.
- A **variant** overrides individual prices when a request's price context matches its `when` clause:
  `processing: batch`, `service_tier: flex | fast | ultrafast | priority`, `speed: fast`, `region: regional`,
  `plan: enterprise`. Each variant has its own start date. `collector.py` documents the keys.
- A price may have **tiers**: `{base, tiers: [{start, price}]}`.
- Each served **version** of a model has `effective_from`, `effective_to`, a status (current, scheduled, or an
  earlier one) and a **basis** that says how its start is known:
  - `published`: the provider states the date.
  - `observed`: first seen in a dated copy of the provider's source, so in effect at least since then.
  - `secondary`: from genai-prices' history, not from the provider.
  - `unknown`: no start is known.

### Pricing semantics

The semantics are those of [genai-prices](https://github.com/pydantic/genai-prices), so its history can be
served unchanged:

- The last price entry whose `start_date` has passed wins. Days are UTC.
- Variants override per price key, and the first match wins.
- A tier switches the whole request to the tier's price once its total input tokens exceed `start`. A
  source's inclusive threshold (xAI's "≥ 200k prompt tokens") is `start` 199999, as genai-prices writes it.
- Usage is priced at its nearest priced ancestor unit (`units.yml`, vendored from genai-prices): a bucket with
  no price of its own is priced as its parent, such as `input_tokens`.

The pricing engine (`pricing.py`) is Weathertop's own. `tests/test_oracle.py` compares it with genai-prices'
calculator across models, dates, price contexts and usage shapes, and allows no difference.

### Estimates

`POST /v1/estimates` takes a list of items (up to `WEATHERTOP_MAX_ESTIMATE_ITEMS`): provider, model id as it
appears in the usage data, timestamp, usage, and an optional price context and `context_tokens`.

- **Usage is disjoint buckets:** each token is counted in exactly one bucket, the most specific that applies.
  `input_tokens` is uncached input. genai-prices' own calculator takes cumulative counts; this API does not.
- Each response line names the price that applied (`priced_as`) and whether a tier applied. Usage with no
  price on the model is listed in `unpriced` and left out of the total, never priced at zero.
- An item that can't be priced carries its own `error`; the other items are still priced.

### Matching model ids

A model reference is matched in this order: the exact id or an alias; genai-prices' match rules for the
model; the id with its trailing snapshot date stripped. The last is a guess, because a dated snapshot can be
priced differently, and the estimate says so in its warnings. For the same reason OpenAI's dated snapshots are
not aliased to their base model.

## Sources

**Primary: each provider's own published sources.** Prices come from the providers, so no single aggregator
can fail or drift unnoticed. There is one collector per source (`primary_*.py`, implementing
`collector.Collector`), found automatically through `repo.PRIMARY_MODULES`.

| Collector | Provider | Reads |
|---|---|---|
| `anthropic-docs` | `anthropic` | The pricing and model-deprecations pages, as Markdown |
| `openai-docs` | `openai` | The pricing and deprecations pages, as Markdown |
| `gemini-api-docs` | `google` | The Gemini API pricing page (its Markdown export, else the HTML page) |
| `vertex-docs` | `google-vertex` | The Vertex AI Model Garden pricing pages (Google's and partner models), HTML |
| `github-docs-copilot` | `github-copilot` | The pricing YAML files in `github/docs`, and the commit history of the main one |
| `devin-docs` | `devin` | The models page of Devin's documentation |
| `xai-docs` | `xai` | The models and pricing pages of xAI's developer docs, as Markdown |
| `typesafe-docs` | `typesafe` | The models page of TypeSafe's docs (a transposed table, one column per model), as Markdown |
| `tavily-docs` | `tavily` | The credits and pricing page of Tavily's docs: the pay-as-you-go price per credit, and the credits each call uses as notes |

- Sources that announce a future price ("$4.00 starting December 1") yield a `published` entry with that start
  date, served as a scheduled version.
- The Copilot collector replays the commits of GitHub's pricing file into `observed` entries dated by commit.
- Inconsistencies inside a provider's page (duplicate rows, a batch price that isn't the stated discount) are
  reported as source warnings in `/v1/drift`.

**Secondary: genai-prices**, in three roles:

1. **History before primary coverage**, labelled `basis: secondary`.
2. **Fallback** for a provider none of whose primary sources has loaded yet (`WEATHERTOP_SECONDARY_FALLBACK`).
   The provider is flagged `fallback` in the API.
3. **Cross-check** in `/v1/drift`.

**LiteLLM** is a cross-check only: it is compared in `/v1/drift` and never served.

`merge.py` decides what is served. For each model of a primary source:

- If the primary price has a dated start, genai-prices' older entries are placed before it.
- If it has none and genai-prices' price on the day the model was first observed agrees, the start date that
  genai-prices records is used (`secondary`), with its older entries before it.
- If they disagree, the primary price is in effect from the day it was first observed (`observed`). Earlier
  days keep the secondary price, and `/v1/drift` shows the disagreement.

Fetching (`sources.py`) uses conditional GETs. Rates are served from memory and refreshed every
`WEATHERTOP_REFRESH_SECONDS` (an hour by default); until something has loaded, the service retries every
`WEATHERTOP_RETRY_SECONDS`. A collector that fails keeps its last good result, and `/v1/sources` shows the
error.

## Snapshots, history and the change feed

- A **snapshot** is one distinct result of a collector, serialised as canonical JSON (`serialize.py`: sorted
  keys, decimals as the strings that were parsed) and identified by its SHA-256. A result equal to the
  previous one only moves that snapshot's `last_seen_at`, so "this price held from A to at least B" is on
  record.
- **History is a fold over a source's snapshots**, oldest first (`history.py`, `Timeline`):
  - The first snapshot that has a model is taken as it is.
  - At each later snapshot, dated entries the collector provides win: past ones are taken as given, and future
    ones replace the scheduled ones held so far, so a withdrawn schedule disappears.
  - If the prices then in effect on the snapshot's day differ from what the snapshot says, an entry starting
    that day (`observed`) records the change. A scheduled price that has become current agrees with what was
    held, so its published date stands.
  - Variants are replaced as a set at a change, which keeps the collector's precedence order.
  - A model missing from the latest snapshot keeps its history and is served as deprecated with a note, so
    past usage can still be priced. If it returns, the fold continues.
- **The change feed** compares consecutive snapshots of a source (`history.diff`). The kinds are
  `model_added`, `model_removed`, `price_changed`, `scheduled_added` and `scheduled_removed`. Prices compare
  as numbers, so a price rewritten from "2.50" to "2.5" is a new snapshot but not a change. A source's first
  snapshot makes no changes. `GET /v1/changes` pages by change id.

## Storage

With `WEATHERTOP_DATABASE_URL` the service writes to Postgres (`store.py`; SQLAlchemy Core with psycopg, and
SQLite in the offline tests). Without it the same history and change feed are kept in memory, from the
process's start.

| Table | Holds |
|---|---|
| `documents` | Every source document as fetched, gzip-compressed, keyed by the SHA-256 of its body. Stored even when the parse fails: a rejected document is what a parser fix needs. |
| `snapshots` | One row per distinct result of a source, with `first_seen_at`, `last_seen_at` and the documents it was read from. For genai-prices only the document's hash is kept. |
| `changes` | The change feed, derived on write. |
| `schema_version` | The migration steps applied. |

- **Migrations** are numbered steps in `migrations.STEPS`, applied at startup under a Postgres advisory lock.
  A step is frozen once released: the schema changes only by adding a step. `store.py` declares the tables it
  queries, and `tests/test_store.py` checks the two agree.
- **The store doesn't serve.** At startup the repository streams the stored snapshots once, folds them into
  memory, and re-parses genai-prices from its stored document, all before the first collection. After that
  it serves from memory and writes behind.
- **Serving never waits on the database.** If the database is unreachable at startup, the service serves from
  the live sources and tries to open it again every minute (`WEATHERTOP_RETRY_SECONDS`) until it opens. A
  write that fails is kept and replayed in order on the same schedule (`pending_writes` in `/v1/sources`);
  after a catch-up the history is rebuilt from the store. The database is not part of `/readyz`.
- **`RateRepository` (`repo.py`) is the only way the API and the pricing engine read rates.**

## API contract

- The contract is `api/openapi.yaml`, generated from the code (`scripts/run.sh openapi`) and committed. The
  UI's types are generated from it, and the tests keep it current.
- Errors are `application/problem+json` with a stable `code` from the `Problem.code` enum (`api.py`):
  `not_ready`, `unknown_provider`, `unknown_model`, `invalid_request`, `too_many_items`, `not_found`,
  `internal_error`. Clients match on `code`.
- Money is a decimal string in every response.
- Responses carry `meta.sources`: the sources behind the data, when each was loaded, and its hash.
- The API is the product. The UI calls only the public `/v1` endpoints, so nothing exists for the UI alone.

## Deployment

The service ships as one container image (`Dockerfile`) with two roles, `serve` (the API and its collectors)
and `ui` (the stateless UI server), plus an optional Postgres. `compose.yaml` runs it on one machine, and
`k8s/` is a Kustomize base for a cluster. The repository's defaults assume the open internet; what one
network needs (mirrors, a CA bundle, a host name, colours) is configuration. See
[deployment.md](deployment.md).

## Rules in force

| Rule | Why |
|---|---|
| Money is `Decimal` end to end, serialised as strings. JSON floats are parsed through `str()`. | A float can't hold a price exactly, and the stored result must be the parse, not a rounding of it. |
| Collectors parse deterministically and fail loudly (`CollectError`) on an unknown layout: a missing table, an unknown column, fewer models than `min_models`. They never guess. | A wrong price is worse than a stale one. On failure the repository keeps the last good result and reports the error. |
| What a source says that can't be represented goes in a model's `notes` or the result's `warnings`. | Nothing is dropped silently. |
| Every collector has a fixture copy of its source, with a README giving its URL and date. Parsing is pure functions over bytes. | The offline test suite never touches the network. |
| History is computed from stored snapshots, never edited by hand. A change to the fold (`history.advance`) needs a synthetic-sequence test. | The fold determines the served history of everything already stored. |
| The API Deployment runs one replica with the `Recreate` strategy. | The collectors run inside the API process and write to the store; two processes must never write at once. |
| The UI server holds no state. | It can run several replicas and roll without restarting the collectors. |
| The database URL lives in `.env` or the `weathertop-db` Secret, never in the settings ConfigMap or a log (`store.redact`). | It holds the password. |
| Outgoing TLS goes through `sources.ssl_context()`: `WEATHERTOP_CA_BUNDLE`, else `$SSL_CERT_FILE`, else the system store. | certifi's bundle doesn't trust a TLS-inspecting proxy. |
| No tracked file names a company, an internal host, a registry or a mirror (`tests/test_contract.py`). | The repository is the same for every site; a site is configuration. |
| `units.yml` is re-vendored only when genai-prices' data format changes. | The oracle test depends on both sides using the same units. |

## Not built yet

- **Alerts on changes.** Nothing notifies anyone of a price change, a new or retired model, an upcoming
  scheduled change or a failing collector; a consumer polls `/v1/changes` and `/v1/sources`. How alerts would
  be delivered (Teams, Slack, email or a webhook) is undecided.
- **Database backups on Kubernetes.** Compose has a `backup` service; the Kubernetes manifests and scripts make
  no backups, so a cluster deployment needs its own (a stored history can't be rebuilt from the sources).
- **Retention.** Every document, snapshot and change is kept forever.
- **Stored LiteLLM documents.** Only genai-prices' documents are stored among the secondary sources, so
  `/v1/drift` is live and has no history.
- **Authentication.** There is none.
- **Contract and negotiated rates.**
- **Vertex AI prices from the Cloud Billing Catalog API.** It is a better-structured source than the HTML
  pages, but needs a Google Cloud API key.
- **Exports in LiteLLM's or genai-prices' format**, for gateways that load a price map.
- **An MCP surface** for agents.
- **More than one API replica.** It would need a lock that picks the writing process.
- **A published image.** `image: weathertop` in `k8s/` is a placeholder; a deployment builds its own.
