# Google pricing fixtures (primary_google.py)

| File | Source | Fetched |
|---|---|---|
| `gemini-api-pricing-2026-11-16.md` | `https://aistudio.google.com/docs/pricing.md.txt` (live, Markdoc layout), unchanged | 2026-11-16 |
| `gemini-api-pricing-2026-12-17.md` | `https://aistudio.google.com/docs/pricing.md.txt` (live, HTML tables after a bare tier label line), unchanged | 2026-12-17 |
| `gemini-api-pricing-2026-10-04.md` | `https://ai.google.dev/gemini-api/docs/pricing.md.txt` (now `https://aistudio.google.com/docs/pricing.md.txt`), Wayback Machine copy of 2026-10-04, gunzipped | 2026-11-16 |
| `gemini-api-pricing-2026-11-02.html` | `https://ai.google.dev/gemini-api/docs/pricing` (now `https://aistudio.google.com/docs/pricing`), Wayback Machine copy of 2026-11-02, minified (see below) | 2026-11-16 |
| `vertex-pricing-2026-11-16.html` | `https://cloud.google.com/model-garden/pricing` (live), minified | 2026-11-16 |
| `vertex-partner-pricing-2026-11-16.html` | `https://cloud.google.com/model-garden/partner-models/pricing` (live), minified | 2026-11-16 |
| `anthropic-model-deprecations.md` | `https://platform.claude.com/docs/en/about-claude/model-deprecations` (markdown), for the Claude id cross-check | 2026-11-16 |

The older Gemini API fixtures come from the Wayback Machine. They are
the pipe-table layout that archived copies still use.

**Minified** HTML: the 2–2.7 MB server-rendered pages were reduced to the elements the parser reads. Script,
style and svg content are dropped. Only `h1`–`h4`, tables (`table/tr/td/th/thead/tbody`), `p/br/li/ul`,
`em/code/sup` and `button role="tab"` (keeping `id` and `track-metadata-eventdetail`) are kept. Tab panels
become `<div role="tabpanel" aria-labelledby=...>`, and all other tags and attributes are dropped. The text is
unchanged. When the fixtures were made, the parsers gave identical results on the full and minified pages.
