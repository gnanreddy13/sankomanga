"""Tests for logs.py (request logging, Server-Timing) and compression."""

import re

import pytest

from anilist import SearchPage, UpstreamBad
from conftest import FakeSource, serve
from logs import CACHE_HIT, CACHE_MISS, mark_cache_result, quote, server_timing


def test_log_requests_without_cache(caplog):
    response = serve(FakeSource(), "GET", "/api/manga/abc")  # answered without the cache

    # e.g. "app;dur=0.1" and nothing about the cache.
    assert re.fullmatch(r"app;dur=\d+\.\d", response.headers["Server-Timing"])
    assert response.status_code == 400

    for piece in ("msg=request", "method=GET", "path=/api/manga/abc", "status=400", "dur_ms="):
        assert piece in caplog.text
    assert "cache=" not in caplog.text
    assert caplog.records[-1].levelname == "INFO"


class MarkingSource(FakeSource):
    """A fake source that reports a cache hit or miss, like the real cache."""

    def __init__(self, result):
        super().__init__()
        self.result = result

    async def search_manga(self, search, page, filters):
        mark_cache_result(self.result)
        return SearchPage(has_next_page=False, media=[])


@pytest.mark.parametrize("result", [CACHE_HIT, CACHE_MISS])
def test_log_requests_with_cache_result(caplog, result):
    response = serve(MarkingSource(result), "GET", "/api/search?q=x")

    assert re.fullmatch(rf'app;dur=\d+\.\d, cache;desc="{result}"', response.headers["Server-Timing"])
    assert "status=200" in caplog.text
    assert f"cache={result}" in caplog.text


def test_server_error_is_logged_as_error(caplog):
    serve(FakeSource(error=UpstreamBad("status 500")), "GET", "/api/search?q=x")

    request_line = [r for r in caplog.records if "msg=request" in r.getMessage()][-1]
    assert request_line.levelname == "ERROR"
    assert "status=502" in request_line.getMessage()


@pytest.mark.parametrize("value, want", [
    ("plain", "plain"),
    ("two words", '"two words"'),
    ('say "hi"', '"say \\"hi\\""'),
    ("", '""'),
    (404, "404"),
])
def test_quote(value, want):
    """Values with spaces are quoted, so log lines stay easy to split."""
    assert quote(value) == want


def test_mark_cache_result_outside_a_request():
    # Must not crash when there's no request being handled.
    mark_cache_result(CACHE_HIT)


@pytest.mark.parametrize("seconds, cache_result, want", [
    (0.001234567, "", "app;dur=1.2"),
    (0.25, CACHE_MISS, 'app;dur=250.0, cache;desc="miss"'),
    (0.00008, CACHE_HIT, 'app;dur=0.1, cache;desc="hit"'),
])
def test_server_timing(seconds, cache_result, want):
    assert server_timing(seconds, cache_result) == want


def big_search_source() -> FakeSource:
    """A source whose search answer is a few KB of repetitive JSON, like a
    real page of results."""
    media = [{"id": i, "title": {"romaji": "Shingeki no Kyojin"}, "format": "MANGA"} for i in range(1, 60)]
    return FakeSource(search_result=SearchPage(has_next_page=False, media=media))


def test_compresses_when_accepted():
    response = serve(big_search_source(), "GET", "/api/search?q=x",
                     headers={"Accept-Encoding": "gzip, deflate, br"})

    assert response.headers["Content-Encoding"] == "gzip"
    assert "Accept-Encoding" in response.headers["Vary"]
    # The test client unzips the body for us, like a browser; the size on the
    # wire is in Content-Length.
    assert int(response.headers["Content-Length"]) < len(response.content)
    assert "Shingeki no Kyojin" in response.text


def test_no_compression_when_not_accepted():
    response = serve(big_search_source(), "GET", "/api/search?q=x", headers={"Accept-Encoding": "identity"})

    assert "Content-Encoding" not in response.headers
    assert response.json()["results"][0]["title"] == "Shingeki no Kyojin"


def test_no_compression_without_body():
    response = serve(FakeSource(), "GET", "/", headers={"Accept-Encoding": "gzip"})
    etag = response.headers["ETag"]

    repeat = serve(FakeSource(), "GET", "/", headers={"Accept-Encoding": "gzip", "If-None-Match": etag})

    # A 304 has no body, so it must not claim to be gzip.
    assert repeat.status_code == 304
    assert "Content-Encoding" not in repeat.headers
    assert repeat.content == b""


def test_gzip_body_is_valid():
    # Decompressing must give back exactly what an uncompressed answer has.
    plain = serve(big_search_source(), "GET", "/api/search?q=x", headers={"Accept-Encoding": "identity"})
    zipped = serve(big_search_source(), "GET", "/api/search?q=x", headers={"Accept-Encoding": "gzip"})
    assert zipped.headers["Content-Encoding"] == "gzip"
    assert zipped.content == plain.content
