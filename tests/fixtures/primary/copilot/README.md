# GitHub Copilot primary-source fixtures

Fetched 2026-11-16 from the github/docs repository (CC-BY-4.0), `main` branch, via
`https://raw.githubusercontent.com/github/docs/main/<path>`. File names are `<parent dir>__<file name>`.

| Fixture | Path in github/docs |
| --- | --- |
| `copilot__models-and-pricing.yml` | `data/tables/copilot/models-and-pricing.yml` |
| `copilot__image-models-and-pricing.yml` | `data/tables/copilot/image-models-and-pricing.yml` |
| `copilot__model-deprecation-history.yml` | `data/tables/copilot/model-deprecation-history.yml` |
| `copilot__model-release-status.yml` | `data/tables/copilot/model-release-status.yml` |
| `variables__copilot.yml` | `data/variables/copilot.yml` |
| `variables__product.yml` | `data/variables/product.yml` |
| `copilot-billing__models-and-pricing.md` | `content/copilot/reference/copilot-billing/models-and-pricing.md` |

`history/`:

- `commits.json` is a trimmed response from
  `https://api.github.com/repos/github/docs/commits?path=data/tables/copilot/models-and-pricing.yml&per_page=100`.
  Only 4 of the 49 commits are kept (sha, author/committer dates, the first line of the message):
  - 698d333 (2026-04-27, the file's first commit)
  - ca52150 (2026-07-09, GPT-5.6 Sol added at $5/$30)
  - d0e8a48 (2026-08-20, Sol 50% promotion)
  - 1cabce7 (2026-08-21, Sol at new list rates)
- `<sha>.yml` is `models-and-pricing.yml` at that commit, from
  `https://raw.githubusercontent.com/github/docs/<sha>/data/tables/copilot/models-and-pricing.yml`.

The trimmed history stops before the current file, so the tests also cover the case where the current prices
differ from the newest commit in history.
