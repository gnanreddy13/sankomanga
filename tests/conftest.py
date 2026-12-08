"""Helpers shared by the tests. pytest loads this file automatically."""

import json

import pytest
from fastapi.testclient import TestClient

from anilist import SearchPage
from main import create_app


class FakeClock:
    """A clock that only moves when a test tells it to, so expiry can be
    tested instantly instead of by waiting 10 minutes."""

    def __init__(self):
        self.current = 1_000_000.0

    def now(self) -> float:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += seconds


class FakeSource:
    """Stands in for AniList in the tests. It returns whatever the test puts
    in it, and remembers what it was asked for."""

    def __init__(self, search_result=None, media=None, popular=None, error=None):
        # What to return (or raise).
        self.search_result = search_result or SearchPage(has_next_page=False, media=[])
        self.media = media or {"id": 1}
        self.popular = popular or []
        self.error = error

        # What it was asked for (None means "not called").
        self.got_search = None
        self.got_page = None
        self.got_filters = None
        self.got_id = None

        # How many times each method was called (used by the cache tests).
        self.search_calls = 0
        self.get_calls = 0
        self.popular_calls = 0

    async def search_manga(self, search, page, filters):
        self.search_calls += 1
        self.got_search, self.got_page, self.got_filters = search, page, filters
        if self.error:
            raise self.error
        return self.search_result

    async def get_manga(self, manga_id):
        self.get_calls += 1
        self.got_id = manga_id
        if self.error:
            raise self.error
        return self.media

    async def popular_manga(self):
        self.popular_calls += 1
        if self.error:
            raise self.error
        return self.popular


def serve(source, method, path, client=("testclient", 50000), headers=None):
    """Sends one request through the whole app and returns the response.
    The test client does this without starting a real server."""
    return TestClient(create_app(source), client=client).request(method, path, headers=headers)


def assert_json(response, status, body):
    """Checks a response's status, content type and body. Bodies are compared
    as JSON values, so spacing and key order don't matter, but every key and
    value (including nulls) does."""
    assert response.status_code == status
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    assert response.json() == json.loads(body)


@pytest.fixture
def clock():
    return FakeClock()
