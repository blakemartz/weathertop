# Weathertop: the web UI

One web application, on the same origin as the API, that does two jobs:

- **Learn** teaches the API: a quickstart, the concepts that make prices subtle, guides, the error codes and
  an API reference.
- **Explore** is dashboards over the data: rates on any date, a model's price history, comparisons,
  estimates, the change feed, and the health of the sources.

It is unauthenticated, like the API. [design.md](design.md) describes the service behind it and
[deployment.md](deployment.md) how it runs.

## Stack

Vite, React 19, TypeScript, Tailwind v4, shadcn/ui components (copied into `ui/src/components/ui`, on Radix),
TanStack Query, React Router and Recharts. Types for the API are generated from `api/openapi.yaml` with
openapi-typescript. Tests use Vitest and Testing Library. Node is pinned in `scripts/tools.sh`.

## Structure

| Path | Holds |
|---|---|
| `ui/src/api/` | `client.ts` (the only way the app calls the API), `schema.d.ts` (generated), `snippets.ts` (a request as curl, Python or TypeScript) |
| `ui/src/app/` | The shell: routes, layout, lazy pages, the query client |
| `ui/src/pages/` | The Explore pages |
| `ui/src/features/learn/` | The Learn pages, their code samples (`examples.json`) and the API reference |
| `ui/src/components/` | Shared pieces (`ApiCall`, `Freshness`, `ErrorNotice`, …) and the shadcn components |
| `ui/src/lib/` | Formatting, CSV, URL parameters |
| `src/weathertop/ui.py` | The UI server |

| Route | Page | API |
|---|---|---|
| `/` | Overview: the providers and their sources, what is scheduled, recent changes | `/v1/providers`, `/v1/scheduled`, `/v1/changes` |
| `/rates` | Every model's rates on a date, with sort, search and filters | `/v1/rates` |
| `/providers/:provider/models/:model` | A model's card and variants, a step chart of its history, its versions | `/v1/rates`, `…/history`, `/v1/changes` |
| `/compare` | Up to six models side by side, and one usage profile priced on each | `/v1/rates`, `POST /v1/estimates` |
| `/estimate` | One workload, or a CSV batch priced at each record's date; results download as CSV | `POST /v1/estimates` |
| `/changes` | The change feed with filters; each change as before and after | `/v1/changes` |
| `/sources` | Source health, the store's state and the drift report | `/v1/sources`, `/v1/drift` |
| `/learn`, `/learn/…` | Get started, Concepts, Costing usage records, Pricing past usage, Following changes, Errors, Use with AI agents | `/skill.md` |
| `/learn/reference` | The API reference | `/openapi.json` |

**The UI server** (`python -m weathertop ui`, a small Starlette app) serves the built app from
`WEATHERTOP_UI_DIR`. A deep link gets `index.html` and the router picks the page; a path with a file extension
or an API path stays a 404. Hashed assets are cached as immutable and `index.html` is revalidated. With
`WEATHERTOP_UI_API_URL` it forwards the API's paths (`/v1`, `/openapi.json`, `/healthz`, `/readyz`, `/docs`,
`/redoc`), so the browser sees one origin and there is no CORS; an Ingress can split the host by path
instead. The API's `/docs` and `/redoc` redirect to `/learn/reference`.

## Rules

- **The UI calls only the public `/v1` API**, through `ui/src/api/client.ts`. A view that needs more data gets
  a documented API endpoint or field, never one for the UI alone. The API is the product; the UI must not
  become a second, private one.
- **Every view shows its API call** (`ApiCall`): the request exactly as the page sent it, as curl, Python and
  TypeScript, with the response and a link to the operation in the reference. The dashboards are worked
  examples.
- **Contract first.** After an API change, run `scripts/run.sh openapi`, then `ui-api`, and commit both.
  `ui-lint` fails when `schema.d.ts` is stale.
- **Money is never computed in the browser.** Prices are shown as the API's decimal strings
  (`lib/format.ts`, `money`), and costs come from `/v1/estimates`. Charts convert to numbers only to draw.
- **The URL is the state.** Filters, dates and selections are in the query string, so any view can be shared.
- **The Content-Security-Policy allows only the page's own origin** (`ui.py`): no inline scripts, and no
  external fonts, scripts or calls. Inline styles are allowed, because Radix needs them.
  `ui/scripts/check-dist.mjs` fails a build whose `index.html` has an inline script.
- **The API reference is the app's own renderer** (`features/learn/Reference.tsx`). It renders the server's
  `/openapi.json` at run time, so it always matches the API it is served with, and each operation has a
  "Try it" form. It is a few kilobytes, and it calls no third party, which the packaged renderers do.
- **Heavy libraries stay in lazy chunks.** Recharts loads only with the Model and Compare pages, and the
  reference is a chunk of its own.
- **The docs' code samples live in `examples.json`.** `tests/test_ui_examples.py` runs each one against the
  fixture API and fails if a page doesn't use it, so the docs can't drift from the API.
- **Colours are CSS variables** (`ui/src/index.css`) with one neutral brand colour, in light and dark themes
  that follow the browser's preference. A deployment's own colours go in its `/branding/theme.css`
  (`WEATHERTOP_UI_BRANDING_DIR`), which the page loads after the app's stylesheet, with no rebuild. They never
  go in the app.
- **The logo has one set of proportions.** The mark is Lucide "mountain" at Lucide's own line weight; its second
  peak is at the W's cap height and its base on the baseline, so the summit rises above the cap line; the
  name is in the regular weight, and the W starts 0.36 x the cap height after the mark.
  `components/Logo.tsx` applies them to the header's live text; `scripts/brand.py` draws everything else from
  them: the logos in `docs/images/` (the README uses the mid-grey `logo.svg`, which reads in both of GitHub's themes), `favicon.svg`, `apple-touch-icon.png` and the link-preview image `og-image.png`
  (the name in Roboto Regular outlines). Change the numbers in both, then rerun the script.
- **Link previews** use Open Graph tags in `index.html`. Their URLs must be absolute, so the UI server fills in
  the origin each page was asked for (`ui.py`).
- **For AI agents:**
  - **The skill:** `skills/weathertop/SKILL.md` is an [Agent Skills](https://agentskills.io/specification)
    skill, written for the public instance. The build serves it at `/skill.md` with `__WEATHERTOP_ORIGIN__` in
    place of `https://weathertop.info`, and `ui.py` fills that in (the plugin in `vite.config.ts`).
  - **The page:** `/learn/agents` copies the skill's text with this origin in it (`virtual:agent-skill`).
  - **The index:** `ui/public/llms.txt` lists the skill and `/openapi.json`, with relative links.
- **The source code link** (header, footer, the skill's install command, `llms.txt`, `skill.md`) is the
  deployment's `WEATHERTOP_UI_SOURCE_URL`, filled in by `ui.py` (the app reads it from a meta tag,
  `lib/source.ts`); empty hides all five.
  - **Tests:** `tests/test_skill.py` checks the skill against the spec and runs every `curl` in it on the
    fixture app, so a change to the API that breaks it fails there. Keep the curls in its simple form: one
    per line, quoted URLs, a single-quoted `-d` body.
- **Every view has loading, empty and error states.** A problem+json `detail` is shown to the user, each view
  says when its data was loaded, and a `503 not_ready` is retried.
- **A layout `grid` that holds a table or code needs explicit columns** (`grid-cols-1`, `minmax(0, …)`), or
  long content widens it.
- **Colour is never the only signal.** The history chart marks how each start is known by line style and
  label as well.

## Develop, test, build

| Command | Does |
|---|---|
| `scripts/run.sh ui-dev` | The API on live sources (port 8000) and Vite with reload (http://localhost:5173), which forwards the API's paths |
| `scripts/run.sh ui-test` | Vitest: helpers, and pages against a stand-in API (`ui/src/test/backend.ts`) |
| `scripts/run.sh ui-lint` | Checks that the generated types match `api/openapi.yaml`, then ESLint and `tsc` |
| `scripts/run.sh ui-api` | Regenerates `ui/src/api/schema.d.ts` |
| `scripts/run.sh ui-build` | `tsc`, `vite build` and `check-dist.mjs`, into `ui/dist` |
| `scripts/run.sh test` | Includes the UI server's tests (`tests/test_ui.py`) and the docs' samples |
| `scripts/run.sh smoke [URL]` | On a running instance: the app at a deep link, its CSP header and one asset, after the API checks |

The image build (`Dockerfile`) runs the same `npm run build` and copies `ui/dist` into the image. When
checking pages in a browser, use a fresh profile: a reused headless Chrome profile can show stale pages.

## Not built yet

- **OpenAPI examples:** examples on every operation and model, and tag descriptions. The reference renders
  whatever the document has.
- **`ETag` and `Cache-Control` on the API's GETs.** TanStack Query caches for a minute meanwhile.
- **An accessibility audit** (axe or Lighthouse). The pages are built to WCAG 2.2 AA but not audited.
- **A browser end-to-end test** (Playwright), including a check that no page scrolls sideways at phone widths
  (320 to 414 px).
- **Sign-in.** If the API gains authentication, the UI server is where a session would live.
