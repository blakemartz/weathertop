"""The real sources still parse, and the service's view of them is sane. Network; scripts/run.sh test live."""

import asyncio
from dataclasses import replace
from datetime import date

import pytest

from weathertop.catalog import Catalog
from weathertop.crosscheck import drift
from weathertop.repo import InMemoryRepository
from weathertop.settings import Settings
from weathertop.sources import http_client

pytestmark = pytest.mark.live

def test_live_sources_load_and_agree_mostly():
    repo = InMemoryRepository(replace(Settings.from_env(), refresh_on_start=False))

    async def run():
        async with http_client(60, None) as client:
            await repo.refresh(client)

    asyncio.run(run())
    for s in repo.sources():
        assert s.last_error is None and s.records, (s.id, s.last_error)
    for p in repo.providers():
        assert not repo.provider_state(p.id).fallback, p.id
    report = drift(Catalog({p.id: p for p in repo.providers()}), repo.external_prices(), date.today())
    # Some disagreements are the signal this service exists for; hundreds means a parser broke.
    assert sum(report.compared.values()) > 800
    different = [d for d in report.disagreements if d.kind == "different"]
    assert len(different) < 50, different[:10]
