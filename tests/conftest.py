from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from weathertop.api import create_app
from weathertop.repo import InMemoryRepository
from weathertop.settings import Settings

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def loaded_repo() -> InMemoryRepository:
    """Secondary sources only, no primary collectors: every provider genai-prices covers is served in
    fallback mode."""
    repo = InMemoryRepository(Settings(refresh_on_start=False), collectors=[])
    repo.load("genai-prices", fixture_bytes("genai-prices-v2.json"))
    repo.load("litellm", fixture_bytes("litellm.json"))
    return repo


@pytest.fixture(scope="session")
def repo() -> InMemoryRepository:
    return loaded_repo()


@pytest.fixture(scope="session")
def client(repo) -> TestClient:
    with TestClient(create_app(Settings(refresh_on_start=False), repo)) as c:
        yield c
