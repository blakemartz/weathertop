"""Checked-in artefacts that must follow the code: the OpenAPI document, the locked requirements, and a checkout's
own names that must stay out of tracked files."""

from pathlib import Path

import pytest
import yaml

from weathertop.api import create_app
from weathertop.settings import Settings

ROOT = Path(__file__).resolve().parents[1]


def test_openapi_is_current():
    generated = create_app(Settings(refresh_on_start=False)).openapi()
    committed = yaml.safe_load((ROOT / "api" / "openapi.yaml").read_text())
    assert committed == generated, "api/openapi.yaml is stale: run scripts/run.sh openapi"


def test_runtime_requirements_match_pyproject():
    import tomllib

    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    lines = [line.strip() for line in (ROOT / "src" / "runtime" / "requirements.in").read_text().splitlines()]
    assert sorted(deps) == sorted(line for line in lines if line and not line.startswith("#"))


# Nothing site-specific belongs in a tracked file (docs/deployment.md). A checkout can list its own names
# (companies, internal hosts, registries) in .site-names, gitignored, one regular expression per line.
def test_site_specific_names_stay_out():
    import subprocess

    names = ROOT / ".site-names"
    if not names.exists():
        pytest.skip("no .site-names file")
    pattern = "|".join(line.strip() for line in names.read_text().splitlines() if line.strip())
    out = subprocess.run(["git", "grep", "-l", "-I", "-i", "-P", pattern], cwd=ROOT, capture_output=True,
                         text=True).stdout.split()
    out = [f for f in out if not f.startswith("tests/fixtures/")]  # copies of the providers' own pages
    assert not out, f"site-specific names in {out}: move them to .env or a site directory (docs/deployment.md)"
