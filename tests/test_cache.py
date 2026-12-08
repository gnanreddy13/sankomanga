"""Tests for cache.py."""

import asyncio

import pytest

from anilist import NotFound, RateLimited, SearchFilters, SearchPage, UpstreamBad, UpstreamUnavailable
from cache import (DETAIL_CACHE_SECONDS, NOT_FOUND_CACHE_SECONDS, SEARCH_CACHE_SECONDS,
                   SHOWCASE_CACHE_SECONDS, CachingSource, TTLCache, search_cache_key)
from conftest import FakeSource
from logs import CACHE_HIT, CACHE_MISS, current_request


def test_get_set_and_expiry(clock):
    cache = TTLCache(10, now=clock.now)

    assert cache.get("a") is None

    cache.set("a", "value", 60)

    clock.advance(59)
    assert cache.get("a").value == "value"

    clock.advance(1)  # now exactly at the expiry time
    assert cache.get("a") is None
    assert cache.entries == {}, "the expired entry should be removed"


def test_size_cap_drops_expired_first(clock):
    cache = TTLCache(3, now=clock.now)
    cache.set("short", 1, 60)
    cache.set("long1", 2, 3600)
    cache.set("long2", 3, 3600)
    clock.advance(120)  # "short" has expired

    cache.set("new", 4, 3600)  # the cache is full: it must make room

    assert len(cache.entries) == 3
    for key in ("long1", "long2", "new"):
        assert cache.get(key) is not None, f"{key} was dropped instead of the expired entry"


def test_size_cap_drops_soonest_to_expire(clock):
    cache = TTLCache(3, now=clock.now)
    cache.set("a", 1, 3 * 3600)
    cache.set("b", 2, 1 * 3600)  # expires soonest
    cache.set("c", 3, 2 * 3600)

    cache.set("d", 4, 3600)  # nothing has expired, so "b" goes

    assert cache.get("b") is None
    for key in ("a", "c", "d"):
        assert cache.get(key) is not None


def test_updating_a_key_does_not_evict(clock):
    cache = TTLCache(2, now=clock.now)
    cache.set("a", 1, 3600)
    cache.set("b", 2, 3600)

    cache.set("a", 10, 3600)  # replaces "a"; the cache doesn't grow

    assert cache.get("a").value == 10
    assert cache.get("b") is not None


def test_never_grows_past_cap(clock):
    cache = TTLCache(50, now=clock.now)
    for i in range(500):
        cache.set(f"key{i}", i, 3600)
    assert len(cache.entries) == 50


def test_many_requests_at_once():
    """Many requests use the cache at the same time, the way simultaneous
    visitors do. They take turns at each await, so the cap still holds."""
    source = FakeSource(media={"id": 1})
    caching = CachingSource(source)
    caching.cache.max_entries = 20

    async def visitor(n):
        for i in range(50):
            await caching.get_manga((n * 7 + i) % 40 + 1)

    async def all_visitors():
        await asyncio.gather(*(visitor(n) for n in range(10)))

    asyncio.run(all_visitors())
    assert len(caching.cache.entries) <= 20


def caching_source(source, clock) -> CachingSource:
    """A CachingSource in front of a fake source, with a fake clock."""
    caching = CachingSource(source)
    caching.cache.now = clock.now
    return caching


def run_recording(coroutine):
    """Runs a call the way a request would, and returns (result, what was
    recorded about the cache). Errors are returned instead of raised."""
    async def run():
        info = {"cache": ""}
        current_request.set(info)
        try:
            return await coroutine, info["cache"]
        except Exception as err:
            return err, info["cache"]
    return asyncio.run(run())


def test_search(clock):
    source = FakeSource(search_result=SearchPage(has_next_page=True, media=[{"id": 1}]))
    caching = caching_source(source, clock)

    # 1st search: a miss, so the source is asked.
    result, cache_result = run_recording(caching.search_manga("One Piece", 1))
    assert len(result.media) == 1
    assert cache_result == CACHE_MISS

    # The same search with different case and spacing: a hit.
    result, cache_result = run_recording(caching.search_manga("  one   PIECE ", 1))
    assert result.has_next_page is True
    assert cache_result == CACHE_HIT
    assert source.search_calls == 1

    # A different page is a different search: a miss.
    asyncio.run(caching.search_manga("one piece", 2))
    assert source.search_calls == 2

    # After 10 minutes the entry has expired: a miss again.
    clock.advance(SEARCH_CACHE_SECONDS)
    asyncio.run(caching.search_manga("one piece", 1))
    assert source.search_calls == 3


def test_detail(clock):
    source = FakeSource(media={"id": 53390})
    caching = caching_source(source, clock)

    asyncio.run(caching.get_manga(53390))

    clock.advance(DETAIL_CACHE_SECONDS - 1)  # just before expiry
    media, cache_result = run_recording(caching.get_manga(53390))
    assert media["id"] == 53390
    assert cache_result == CACHE_HIT
    assert source.get_calls == 1

    clock.advance(1)  # now expired
    asyncio.run(caching.get_manga(53390))
    assert source.get_calls == 2


def test_remembers_not_found(clock):
    source = FakeSource(error=NotFound())
    caching = caching_source(source, clock)

    run_recording(caching.get_manga(999))

    error, cache_result = run_recording(caching.get_manga(999))
    assert isinstance(error, NotFound)
    assert cache_result == CACHE_HIT
    assert source.get_calls == 1

    clock.advance(NOT_FOUND_CACHE_SECONDS)
    run_recording(caching.get_manga(999))
    assert source.get_calls == 2


@pytest.mark.parametrize("error", [UpstreamUnavailable(), UpstreamBad(), RateLimited(30)],
                         ids=["unavailable", "bad response", "rate limited"])
def test_never_caches_upstream_errors(clock, error):
    source = FakeSource(error=error)
    caching = caching_source(source, clock)

    for _ in range(2):
        run_recording(caching.get_manga(1))
        run_recording(caching.search_manga("x", 1))

    assert source.get_calls == 2
    assert source.search_calls == 2


def test_search_cache_key():
    assert search_cache_key("One  Piece ", 1) == search_cache_key("one piece", 1)
    assert search_cache_key("one piece", 1) != search_cache_key("one piece", 2)


def test_search_cache_key_with_filters():
    romance_top = SearchFilters(genres=("Romance",), sort="top")
    assert search_cache_key("", 1, romance_top) == "search:1:top::Romance:"

    # A different sort, status or genre is a different search.
    assert search_cache_key("", 1, romance_top) != search_cache_key("", 1, SearchFilters(genres=("Romance",), sort="popular"))
    assert search_cache_key("", 1, romance_top) != search_cache_key("", 1, SearchFilters(genres=("Romance",), status="finished", sort="top"))
    assert search_cache_key("", 1, romance_top) != search_cache_key("", 1, SearchFilters(genres=("Comedy",), sort="top"))

    # The order genres were picked in doesn't matter.
    assert search_cache_key("", 1, SearchFilters(genres=("Romance", "Comedy"))) == \
        search_cache_key("", 1, SearchFilters(genres=("Comedy", "Romance")))


def test_showcase(clock):
    source = FakeSource(popular=[{"id": 1}, {"id": 2}])
    caching = caching_source(source, clock)

    asyncio.run(caching.popular_manga())

    clock.advance(SHOWCASE_CACHE_SECONDS - 1)
    popular, cache_result = run_recording(caching.popular_manga())
    assert len(popular) == 2
    assert cache_result == CACHE_HIT
    assert source.popular_calls == 1

    clock.advance(1)  # now expired
    asyncio.run(caching.popular_manga())
    assert source.popular_calls == 2


def test_showcase_errors_not_cached(clock):
    source = FakeSource(error=UpstreamUnavailable())
    caching = caching_source(source, clock)

    run_recording(caching.popular_manga())
    run_recording(caching.popular_manga())

    assert source.popular_calls == 2


class ShowcaseSource(FakeSource):
    """A fake source for the keep_showcase_warm tests. It fails the first
    fail_first calls."""

    def __init__(self, fail_first=0):
        super().__init__(popular=[{"id": 1}])
        self.fail_first = fail_first

    async def popular_manga(self):
        self.popular_calls += 1
        if self.popular_calls <= self.fail_first:
            raise UpstreamUnavailable()
        return self.popular


def run_warming_until(source, caching, calls, every, retry_after):
    """Runs keep_showcase_warm in the background until the source has been
    called `calls` times (or a second has passed), then stops it, the way
    main.py does when the server stops."""
    async def run():
        warming = asyncio.create_task(caching.keep_showcase_warm(every, retry_after))
        for _ in range(100):
            if source.popular_calls >= calls:
                break
            await asyncio.sleep(0.01)
        warming.cancel()
        # Waiting for it shows it really stops: if it didn't, this would hang.
        with pytest.raises(asyncio.CancelledError):
            await warming
    asyncio.run(run())


def test_keep_showcase_warm_fills_cache_at_start():
    source = ShowcaseSource()
    caching = CachingSource(source)

    run_warming_until(source, caching, calls=1, every=3600, retry_after=3600)

    # A visitor now gets the covers from the cache: no wait for AniList.
    popular, cache_result = run_recording(caching.popular_manga())
    assert popular == [{"id": 1}]
    assert cache_result == CACHE_HIT


def test_keep_showcase_warm_refreshes_on_schedule():
    source = ShowcaseSource()
    caching = CachingSource(source)

    run_warming_until(source, caching, calls=3, every=0.01, retry_after=3600)

    assert source.popular_calls >= 3  # the first fetch, then two refreshes


def test_keep_showcase_warm_retries_after_failure(caplog):
    source = ShowcaseSource(fail_first=1)  # AniList fails the first time
    caching = CachingSource(source)

    # A long refresh interval and a short retry: a second call can only come
    # from the retry.
    run_warming_until(source, caching, calls=2, every=3600, retry_after=0.01)

    assert source.popular_calls >= 2
    assert caching.cache.get("showcase") is not None, "the retry should have filled the cache"
    assert "could not refresh the showcase covers" in caplog.text
