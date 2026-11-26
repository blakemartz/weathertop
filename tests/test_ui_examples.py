"""The code samples in the docs (ui/src/features/learn/examples.json) work against the API: run on the fixture
app with every primary collector, so the docs can't drift from the API (docs/ui.md)."""

import json
from pathlib import Path

import pytest

from .test_integration import primary  # noqa: F401 (the fixture app)

EXAMPLES = json.loads((Path(__file__).resolve().parents[1] / "ui/src/features/learn/examples.json").read_text())
NAMES = sorted(k for k in EXAMPLES if not k.startswith("_"))


@pytest.mark.parametrize("name", NAMES)
def test_doc_example_runs(primary, name):  # noqa: F811
    ex = EXAMPLES[name]
    r = primary.request(ex["method"], ex["path"], params=ex.get("query"), json=ex.get("body"))
    assert r.status_code == ex.get("expect_status", 200), (name, r.text[:500])
    body = r.json()
    if "expect_status" in ex:
        assert body["code"], body  # problem+json
        return
    if ex["path"] == "/v1/estimates":
        assert body["errors"] == 0, [i["error"] for i in body["items"]]
    if ex["path"] == "/v1/rates":
        assert body["rates"], name


def test_every_example_is_used_by_a_page():
    pages = (Path(__file__).resolve().parents[1] / "ui/src/features/learn/pages.tsx").read_text()
    unused = [n for n in NAMES if f'name="{n}"' not in pages]
    assert not unused, f"examples.json entries no page shows: {unused}"
