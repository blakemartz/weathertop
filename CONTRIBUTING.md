# Contributing

```sh
scripts/run.sh test       # the offline suite: fixtures only, no network
scripts/run.sh lint
scripts/run.sh ui-test && scripts/run.sh ui-lint
```

- **Design first.** [docs/design.md](docs/design.md) is the current design and its rules; a change that
  alters one updates it.
- **Collectors** parse deterministically and fail loudly (`CollectError`) on a layout they don't know; they
  never guess. A new or changed collector comes with a fixture copy of the source and a README giving its URL
  and date (`tests/fixtures/primary/`). Read the conventions in `src/weathertop/collector.py`.
- **The API contract** is generated: after changing the API run `scripts/run.sh openapi`, then `ui-api`, and
  commit both.
- **Money** is `Decimal` end to end, serialised as strings; the browser never computes it.
- **Storage** changes are a new step in `migrations.STEPS`; a released step is never edited.
- **Nothing site-specific** in tracked files: no company names, internal hosts, registries or mirrors. Those
  belong in `.env` or a site directory ([docs/deployment.md](docs/deployment.md)). List your own names, one
  regular expression per line, in `.site-names` (gitignored) and the test suite fails if a tracked file has one.

## Releasing

Releases are tags on `main`, `vX.Y.Z`, following semantic versioning.

1. Set the version in `pyproject.toml`, `src/weathertop/__init__.py` and `ui/package.json`, run
   `scripts/run.sh openapi`, and merge to `main`.
2. Tag the merge and push the tag: `git tag vX.Y.Z && git push origin vX.Y.Z`. CI checks that the tag matches
   the version, runs the tests and publishes the image as `X.Y.Z`, `X.Y` and `latest`.
3. Publish the notes: `gh release create vX.Y.Z --generate-notes`, then edit them to say what changed for
   people running it (new settings, migrations, anything to do when updating).
