"""Collector results to canonical JSON and back, on every primary fixture."""

import asyncio
import json
import subprocess
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from weathertop import primary_anthropic as pa
from weathertop import primary_devin as pdv
from weathertop import primary_google as pg
from weathertop import primary_openai as po
from weathertop import primary_tavily as ptv
from weathertop import primary_typesafe as pt
from weathertop import primary_xai as px
from weathertop import serialize
from weathertop.catalog import Price, PriceEntry
from weathertop.collector import CollectResult

from . import test_integration, test_primary_copilot
from .test_merge import primary_model

ROOT = Path(__file__).resolve().parents[1]


def _collect(collector, fetch) -> CollectResult:
    return asyncio.run(collector.collect(fetch))


COLLECTORS = {
    "anthropic-docs": lambda: _collect(pa.AnthropicDocsCollector(), test_integration.fetch),
    "openai-docs": lambda: _collect(po.OpenAIDocsCollector(), test_integration.fetch),
    "gemini-api-docs": lambda: _collect(pg.GeminiApiCollector(), test_integration.fetch),
    "vertex-docs": lambda: _collect(pg.VertexCollector(), test_integration.fetch),
    "github-docs-copilot": test_primary_copilot.collect,  # with its git history: dated, observed entries
    "devin-docs": lambda: _collect(pdv.DevinCollector(), test_integration.fetch),
    "xai-docs": lambda: _collect(px.XaiDocsCollector(), test_integration.fetch),
    "typesafe-docs": lambda: _collect(pt.TypeSafeDocsCollector(), test_integration.fetch),
    "tavily-docs": lambda: _collect(ptv.TavilyDocsCollector(), test_integration.fetch),
}


@pytest.mark.parametrize("collector_id", sorted(COLLECTORS))
def test_round_trip_on_every_primary_fixture(collector_id):
    result = COLLECTORS[collector_id]()
    data = serialize.dump_result(result)
    back = serialize.load_result(data)
    assert back == result  # dataclass equality: every model, entry, variant, tier, plan and allowance
    assert serialize.dump_result(back) == data  # and the bytes are canonical
    # Decimals are kept exactly as parsed, not normalised.
    for m, m2 in zip(result.models, back.models, strict=True):
        for e, e2 in zip(m.entries, m2.entries, strict=True):
            assert {k: str(p.base) for k, p in e.prices.items()} == {k: str(p.base) for k, p in e2.prices.items()}


def test_hash_is_stable_across_processes():
    # A fresh interpreter (another hash seed, so another set order) gives the same bytes for every collector.
    # Without it each restart of the service would store a new snapshot (it once did: set-ordered warnings).
    script = ("import sys; sys.path[:0] = ['src', '.']\n"
              "from tests.test_serialize import COLLECTORS\n"
              "from weathertop import serialize\n"
              "for cid in sorted(COLLECTORS):\n"
              "    print(cid, serialize.result_sha256(serialize.dump_result(COLLECTORS[cid]())))\n")
    runs = {subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, check=True,
                           env={"PYTHONHASHSEED": seed, "PATH": ""}).stdout for seed in ("1", "2", "3")}
    assert len(runs) == 1, runs


def test_encoding():
    m = primary_model("gpt-x", input_mtok="2.50", output_mtok="10")
    m.entries.append(PriceEntry(date(2027, 1, 1), {"input_mtok": Price(Decimal("3"))}, "published", "fake-openai"))
    m.versions()  # fills the private cache, which isn't stored
    doc = json.loads(serialize.dump_result(CollectResult(models=[m], warnings=["w"])))
    assert doc["format"] == serialize.FORMAT
    model = doc["result"]["models"][0]
    assert "_versions" not in model
    assert model["entries"][0]["prices"]["input_mtok"] == {"base": "2.50", "tiers": []}
    assert model["entries"][1]["start_date"] == "2027-01-01"


def test_older_json_takes_defaults_and_ignores_unknown_fields():
    m = primary_model("gpt-x", input_mtok="1")
    doc = json.loads(serialize.dump_result(CollectResult(models=[m])))
    del doc["result"]["models"][0]["notes"]
    doc["result"]["models"][0]["some_future_field"] = 1
    back = serialize.load_result(doc)
    assert back.models[0].notes == [] and back.models[0].id == "gpt-x"
    doc["format"] = 99
    with pytest.raises(ValueError, match="format"):
        serialize.load_result(doc)


def test_floats_and_datetimes_are_refused():
    with pytest.raises(TypeError, match="Decimal"):
        serialize.canonical({"price": 1.5})
    with pytest.raises(TypeError, match="by day"):
        serialize.canonical(datetime(2026, 1, 1))
