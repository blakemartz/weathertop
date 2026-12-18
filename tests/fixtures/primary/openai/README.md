# OpenAI primary-source fixtures

Copies of OpenAI's own pricing pages (markdown), used by `tests/test_primary_openai.py`. Don't edit by hand.

- `pricing.md`: https://developers.openai.com/api/docs/pricing.md, fetched 2026-11-16.
- `pricing-2026-11-25.md`: the same page, fetched 2026-11-25: Ultrafast priced twice for GPT-6.2 Astra and Sol
  (promotion prices now, list prices from a stated date).
- `pricing-2026-12-17.md`: the same page, fetched 2026-12-17: the long-context threshold in a sentence ("use
  Short for requests with up to 272,000 input tokens") instead of a footnote.
- `deprecations.md`: https://developers.openai.com/api/docs/deprecations.md, fetched 2026-11-16.
