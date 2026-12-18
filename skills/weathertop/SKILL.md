---
name: weathertop
description: Look up the current and past list prices of AI models (OpenAI, Anthropic, Google Gemini API, Google Vertex AI, GitHub Copilot, Devin, xAI, TypeSafe) and of Tavily's API credits, and price usage at the rates of the day it happened, through the free Weathertop API (no key). Use when asked what a model costs or cost on a date, how its prices changed, what announced price changes are coming, or what some usage, a usage export or a workload costs or would cost.
license: Apache-2.0
metadata:
  homepage: https://weathertop.info
  source: https://github.com/blakemartz/weathertop
---

# Weathertop: AI model prices and usage costs

Weathertop reads each AI provider's official pricing pages every hour and keeps every price it has seen, with
the day it took effect. Ask it for a model's prices on any day, or send usage and get its cost at the rates of
the day it happened.

- **Base URL:** https://weathertop.info. Plain HTTP and JSON, no key, no sign-up.
- **Full contract:** https://weathertop.info/openapi.json. Fetch it only when a detail here isn't enough.
- **Limits:** a public service, rate-limited per client. A `429` has a `Retry-After` header; wait that long and retry.
  Make one estimates call with many items, not many calls with one item each.

## Rules

1. **Money is decimal strings in USD.** `"price": "5", "per": 1000000` is $5 per 1M units (tokens, unless `unit`
   says otherwise). Parse with a decimal type, never a float, and keep the strings when you report them.
2. **Let the API compute costs.** Don't multiply prices yourself: long-context tiers, variants (batch, flex,
   priority), caching and fallbacks to parent prices are easy to get wrong. Use `POST /v1/estimates`.
3. **A date matters.** Prices change. Use the day the usage happened, as a UTC date or timestamp.
4. **Model ids are the provider's API ids.** Dated snapshots, aliases and Vertex paths match too
   (`gpt-4o-2024-08-06`, `publishers/anthropic/models/claude-opus-4-6@20260301`). If an id doesn't match, list
   the provider's models instead of guessing.
5. **Say where a price came from** when it matters: each rate card has `source_url`, and its `version` has
   `effective_from`, `status` and `basis`.

## Providers and models

| `provider` | Who bills the usage |
|---|---|
| `openai` | OpenAI API |
| `anthropic` | Anthropic API |
| `google` | Google Gemini API |
| `google-vertex` | Google Vertex AI, including Claude through Google Cloud |
| `github-copilot` | GitHub Copilot |
| `devin` | Devin (Cognition) |
| `xai` | xAI (Grok) |
| `typesafe` | TypeSafe (Jev) |
| `tavily` | Tavily (web search for agents), priced per API credit |

The same model can cost differently through different providers (Claude on `anthropic` and on `google-vertex`).
Tavily has one rate card, `credits`: send the credits its responses report (`usage.credits`) in the `credits`
bucket. Its notes say how many credits each kind of call uses.

```sh
curl -s "https://weathertop.info/v1/providers"
curl -s "https://weathertop.info/v1/providers/anthropic/models"
```

`/v1/providers` also says, per provider, whether it is on `fallback`. When `fallback` is `true`, the official page
couldn't be read, so the prices come from genai-prices, a third-party dataset. Mention that if you rely on them.

## A model's prices

```sh
curl -s "https://weathertop.info/v1/rates?provider=anthropic&model=claude-opus-4-6"
curl -s "https://weathertop.info/v1/rates?provider=anthropic&model=claude-opus-4-6&as_of=2026-02-01"
```

- Leave out `model` for every model of the provider.
- `as_of` is a UTC day, past or future. A future day includes prices the provider has announced.

Each entry in `rates` is a rate card. In it, `version.prices` lists one price per usage bucket (`dimension`),
each with `price`, `per` and any `tiers`. A tier switches the whole request to its prices once total input tokens
exceed its `start`. `version.variants` lists prices that differ for batch, a service tier, a region and so on.

## Price history and announced changes

```sh
curl -s "https://weathertop.info/v1/providers/anthropic/models/claude-opus-4-6/history"
curl -s "https://weathertop.info/v1/scheduled"
curl -s "https://weathertop.info/v1/changes?order=desc&limit=10"
```

- **`history`:** every version, oldest first. Each is in effect over `[effective_from, effective_to)`, with
  `null` meaning unbounded, and has a `status` of `superseded`, `current` or `scheduled`.
- **`basis`:** how a version's start date is known.
  - `published`: the provider states it.
  - `observed`: first seen on the provider's page; the price may be older.
  - `secondary`: from genai-prices' history.
  - `unknown`: not recorded.
- **`scheduled`:** prices the providers have announced for a later date.
- **`changes`:** a feed of what changed on the official pages, with the `kind`s `price_changed`, `model_added`,
  `model_removed`, `scheduled_added` and `scheduled_removed`.
  - Filter with `provider`, `model` and `kind`.
  - To follow it, read oldest first (the default order) with `after=<last id seen>`; `next_after` says there's more.

## The cost of usage

```sh
curl -s https://weathertop.info/v1/estimates -H 'content-type: application/json' -d '{"items": [
  {"id": "row-1", "provider": "anthropic", "model": "claude-opus-4-6", "timestamp": "2026-11-01T10:00:00Z",
   "usage": {"input_tokens": 250000, "cache_read_tokens": 40000, "output_tokens": 1000}},
  {"id": "row-2", "provider": "anthropic", "model": "claude-opus-4-6", "timestamp": "2026-11-01",
   "usage": {"input_tokens": 1000000}, "price_context": {"processing": "batch"}}
]}'
```

**Each item:**
- `provider` and `model` (required).
- `usage` (required): token counts in buckets.
- `timestamp`: a UTC date or datetime; the default is now.
- `id`: your own reference, echoed back.
- `price_context`: selects variants (below).
- `context_tokens`: the total prompt size, for long-context tiers. The default is the sum of the input buckets.

**Usage buckets are disjoint:** count each token in exactly one bucket, the most specific one. The buckets:
- `input_tokens` (uncached input) and `output_tokens`
- `cache_read_tokens`, `cache_write_tokens` (5-minute) and `cache_write_1h_tokens`
- `credits` (Tavily)
- others such as audio and image: `GET /v1/dimensions` lists them all

Map provider usage like this:

| Provider usage field | Send as |
|---|---|
| Anthropic `input_tokens` | `input_tokens` |
| Anthropic `cache_read_input_tokens` | `cache_read_tokens` |
| Anthropic `cache_creation.ephemeral_5m_input_tokens` | `cache_write_tokens` |
| Anthropic `cache_creation.ephemeral_1h_input_tokens` | `cache_write_1h_tokens` |
| OpenAI or xAI `input_tokens` | `input_tokens` **minus** `cached_tokens` (they include it) |
| OpenAI or xAI `cached_tokens` | `cache_read_tokens` |
| `output_tokens` | `output_tokens` |

**`price_context`** selects variants. Keys combine.
- `{"processing": "batch"}`
- `{"service_tier": "flex"}`, or `"priority"`, `"fast"`, `"ultrafast"`
- `{"speed": "fast"}`: Anthropic fast mode
- `{"region": "regional"}`: Vertex non-global endpoints, Anthropic US-only inference, xAI's US endpoint,
  TypeSafe's US-only endpoint
- `{"plan": "enterprise"}`: Devin

If a model has no such variant on that day, the item says so in `warnings` and standard prices are used.

**The response:**
- `total` is the batch's cost, and `items` are in request order.
- Each item has:
  - `total` and `lines`: per bucket, `quantity`, `unit_price`, `per`, `cost`, and `tier_above_input_tokens` when a tier applied;
  - `matched_model`, `rate_date` and `version_effective_from`;
  - `unpriced`: usage the model has no price for. It is left out of `total`, never priced at zero, so report it;
  - `warnings`, for example a model id matched only by stripping its date;
  - `error`, when the item couldn't be priced. The rest of the batch is still priced, and the top-level `errors` counts those items.

**Batches:** one call takes many items, up to the server's limit. Over it, the call fails with `too_many_items`
and the message gives the limit, so split the items into batches of that size.

## Errors

Every error is `application/problem+json` with a stable `code`. Match on `code`, not on the message.

| `code` | Status | What to do |
|---|---|---|
| `unknown_provider` | 404 | Use an id from `GET /v1/providers`. |
| `unknown_model` | 404 | List `GET /v1/providers/{provider}/models` and pick the right id; ask the user if it's ambiguous. |
| `invalid_request` | 422 | Fix the request; `errors` lists each problem and where it is. |
| `too_many_items` | 422 | Split the estimate into smaller batches. |
| `not_ready` | 503 | The service just started; retry in a few seconds. |
| `not_found` | 404 | Wrong path; check the endpoint. |
| `internal_error` | 500 | A bug in Weathertop; don't retry, report it. |
