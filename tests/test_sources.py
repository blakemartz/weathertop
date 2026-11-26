"""Fetching: conditional GETs, keeping the last good copy, refresh status."""

import asyncio

import httpx

from weathertop.repo import InMemoryRepository
from weathertop.settings import Settings

from .conftest import FIXTURES, fixture_bytes

FIXTURES_PRIMARY = FIXTURES / "primary"

GP = "https://example.test/gp.json"


def _repo() -> InMemoryRepository:
    return InMemoryRepository(Settings(refresh_on_start=False, genai_prices_url=GP, litellm_url=""), collectors=[])


def test_conditional_get_and_last_good_copy():
    calls = []
    responses = iter([
        httpx.Response(200, content=fixture_bytes("genai-prices-v2.json"), headers={"ETag": '"v1"'}),
        httpx.Response(304),
        httpx.Response(200, content=b"{not json", headers={"ETag": '"v2"'}),
        httpx.Response(500),
    ])

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.headers.get("If-None-Match"))
        return next(responses)

    repo = _repo()

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert await repo.refresh(client) and repo.ready()
            first = repo.sources()[0].sha256
            assert await repo.refresh(client)  # 304: unchanged
            assert repo.sources()[0].sha256 == first
            assert not await repo.refresh(client)  # broken document: keep serving the last good one
            status = repo.sources()[0]
            assert repo.ready() and status.sha256 == first and "JSONDecodeError" in status.last_error
            assert status.etag == '"v1"'  # the broken document's ETag isn't remembered
            assert not await repo.refresh(client)
            assert "500" in repo.sources()[0].last_error

    asyncio.run(run())
    assert calls == [None, '"v1"', '"v1"', '"v1"']


def test_file_urls(tmp_path):
    path = tmp_path / "gp.json"
    path.write_bytes(fixture_bytes("genai-prices-v2.json"))
    repo = InMemoryRepository(Settings(refresh_on_start=False, genai_prices_url=path.as_uri(), litellm_url=""),
                              collectors=[])

    async def run():
        async with httpx.AsyncClient() as client:
            assert await repo.refresh(client)

    asyncio.run(run())
    assert repo.ready() and repo.sources()[0].records > 200
