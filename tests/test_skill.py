"""The agent skill (skills/weathertop/SKILL.md, served at /skill.md; docs/ui.md): it follows the Agent Skills
specification (https://agentskills.io/specification), and every call in it works on the fixture app, so it
can't drift from the API."""

import json
import re
import shlex
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import pytest
import yaml

from .test_integration import primary  # noqa: F401 (the fixture app)

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/weathertop/SKILL.md"
TEXT = SKILL.read_text()
ORIGIN = "https://weathertop.info"  # the public instance; ui/vite.config.ts replaces it when serving


def _frontmatter() -> tuple[dict, str]:
    _, head, body = TEXT.split("---\n", 2)
    return yaml.safe_load(head), body


def _calls() -> list[tuple[str, str, dict, object]]:
    """Every curl command in the skill's sh blocks: (method, path, query, body)."""
    calls = []
    for block in re.findall(r"```sh\n(.*?)```", TEXT, re.S):
        for cmd in re.split(r"\n(?=curl )", block.strip()):
            args = shlex.split(cmd)
            url = next(a for a in args if a.startswith(ORIGIN))
            body = json.loads(args[args.index("-d") + 1]) if "-d" in args else None
            parts = urlsplit(url)
            calls.append(("POST" if body is not None else "GET", parts.path, dict(parse_qsl(parts.query)), body))
    return calls


def test_the_skill_follows_the_agent_skills_specification():
    meta, body = _frontmatter()
    assert meta["name"] == SKILL.parent.name and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", meta["name"])
    assert 1 <= len(meta["description"]) <= 1024
    assert set(meta) <= {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
    assert all(isinstance(v, str) for v in meta.get("metadata", {}).values())
    assert len(TEXT.splitlines()) < 500  # the spec's limit for SKILL.md; move detail to references/ instead


def test_every_provider_is_in_the_skill(primary):  # noqa: F811
    for p in primary.get("/v1/providers").json()["providers"]:
        assert f"| `{p['id']}` |" in TEXT, p["id"]


@pytest.mark.parametrize("call", _calls(), ids=lambda c: f"{c[0]} {c[1]}")
def test_every_call_in_the_skill_works(primary, call):  # noqa: F811
    method, path, query, body = call
    r = primary.request(method, path, params=query, json=body)
    assert r.status_code == 200, (path, r.text[:500])
    if path == "/v1/estimates":
        assert r.json()["errors"] == 0, [i["error"] for i in r.json()["items"]]
