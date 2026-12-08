"""Keeps recent AniList answers in memory for a short time.

Repeated searches and title pages then don't call AniList again. That makes
them much faster and saves AniList's rate limit (30 requests a minute).

AniList's terms forbid using their API as a data store or mass-collecting
it, so this cache is deliberately small and short-lived: every entry
expires, and there's a hard cap on how many entries it holds.

It's a shared cache: everyone gets the same cached answers. Only public
data may ever go in it, never anything user-specific.

Like ratelimit.py, nothing in TTLCache awaits, so it needs no locks.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

from anilist import NotFound, SearchFilters, SearchPage
from logs import CACHE_HIT, CACHE_MISS, log, mark_cache_result

# How long search results are kept, in seconds. People repeat popular
# searches, and results barely change within 10 minutes.
SEARCH_CACHE_SECONDS = 10 * 60

# How long a title page is kept. Chapter counts and scores change slowly, and
# people often go back and forth between search results and title pages.
DETAIL_CACHE_SECONDS = 60 * 60

# How long we remember that an id doesn't exist (or is filtered out). This
# stops anyone from spending our AniList budget by requesting the same
# missing id over and over.
NOT_FOUND_CACHE_SECONDS = 10 * 60

# How long the home page's popular covers are kept. Popularity rankings
# barely move within hours, so we ask AniList at most about 4 times a day.
SHOWCASE_CACHE_SECONDS = 6 * 60 * 60

# How often keep_showcase_warm asks AniList for fresh covers: a while before
# the cached ones expire, so a visitor never finds them missing and has to
# wait for AniList.
SHOWCASE_REFRESH_SECONDS = 5 * 60 * 60

# How soon keep_showcase_warm tries again when AniList didn't answer: soon
# enough to recover quickly, rarely enough not to pester AniList while it's
# having trouble.
SHOWCASE_RETRY_SECONDS = 2 * 60

# The cache's size cap. Each entry is a few KB at most, so 1,000 entries is
# a few MB: tiny next to AniList's catalog of about 100,000 manga, and never
# a growing copy of it.
MAX_CACHE_ENTRIES = 1000

# What we store for an id AniList said doesn't exist.
NOT_FOUND = object()


@dataclass
class CacheEntry:
    value: Any  # a SearchPage, a manga dict, a list of them, or NOT_FOUND
    expires: float


class TTLCache:
    """A size-capped dict whose entries expire ("TTL" = time to live)."""

    def __init__(self, max_entries: int, now=time.monotonic):
        self.entries: dict[str, CacheEntry] = {}
        self.max_entries = max_entries
        # now is replaceable so tests can use a fake clock and test expiry
        # without actually waiting.
        self.now = now

    def get(self, key: str) -> CacheEntry | None:
        """The entry for key, if there is one and it hasn't expired."""
        entry = self.entries.get(key)
        if entry is None:
            return None
        if self.now() >= entry.expires:
            del self.entries[key]  # expired: forget it now
            return None
        return entry

    def set(self, key: str, value: Any, seconds: float) -> None:
        """Stores a value for the given number of seconds."""
        # Only a brand-new key can make the cache grow, so only then do we
        # need to check the size cap.
        if key not in self.entries and len(self.entries) >= self.max_entries:
            self.make_room()
        self.entries[key] = CacheEntry(value, self.now() + seconds)

    def make_room(self) -> None:
        """Frees at least one slot.

        It first drops every expired entry; if none had expired, it drops the
        entry that would expire soonest. It looks through every entry, which
        is fine for 1,000 entries (well under a millisecond).
        """
        now = self.now()
        self.entries = {key: entry for key, entry in self.entries.items() if now < entry.expires}
        if len(self.entries) >= self.max_entries:
            soonest = min(self.entries, key=lambda key: self.entries[key].expires)
            del self.entries[soonest]


class CachingSource:
    """Answers from the cache when it can, and otherwise asks the next source
    (the AniList client) and remembers the answer.

    It has the same three methods as the AniList client, so the handlers
    can't tell the difference.

    Cached values are shared between requests, so code that reads them
    (api_responses.py) must never change them. It only reads today.
    """

    def __init__(self, next_source):
        self.next = next_source
        self.cache = TTLCache(MAX_CACHE_ENTRIES)

    async def search_manga(self, search: str, page: int, filters: SearchFilters = SearchFilters()) -> SearchPage:
        key = search_cache_key(search, page, filters)

        if entry := self.cache.get(key):
            mark_cache_result(CACHE_HIT)
            return entry.value
        mark_cache_result(CACHE_MISS)

        # If this raises, nothing is cached: next time, try again.
        result = await self.next.search_manga(search, page, filters)
        self.cache.set(key, result, SEARCH_CACHE_SECONDS)
        return result

    async def get_manga(self, manga_id: int) -> dict:
        key = f"manga:{manga_id}"

        if entry := self.cache.get(key):
            mark_cache_result(CACHE_HIT)
            if entry.value is NOT_FOUND:
                raise NotFound("anilist: not found")  # a remembered "not found"
            return entry.value
        mark_cache_result(CACHE_MISS)

        try:
            media = await self.next.get_manga(manga_id)
        except NotFound:
            # Remember "not found", but only briefly. Other errors (AniList
            # trouble) are never cached.
            self.cache.set(key, NOT_FOUND, NOT_FOUND_CACHE_SECONDS)
            raise
        self.cache.set(key, media, DETAIL_CACHE_SECONDS)
        return media

    async def popular_manga(self) -> list[dict]:
        """Normally answers from the cache, which keep_showcase_warm keeps
        filled. Asking AniList here is the fallback for when that hasn't
        managed to yet (just after starting, or while AniList is down)."""
        if entry := self.cache.get("showcase"):
            mark_cache_result(CACHE_HIT)
            return entry.value
        mark_cache_result(CACHE_MISS)

        return await self.refresh_showcase()

    async def refresh_showcase(self) -> list[dict]:
        """Asks the next source (AniList) for the showcase covers and stores
        them, replacing any cached ones."""
        popular = await self.next.popular_manga()
        self.cache.set("showcase", popular, SHOWCASE_CACHE_SECONDS)
        return popular

    async def keep_showcase_warm(self, every: float = SHOWCASE_REFRESH_SECONDS,
                                 retry_after: float = SHOWCASE_RETRY_SECONDS) -> None:
        """Keeps the home page's covers ready in the cache, so no visitor ever
        waits for AniList.

        Asking AniList takes about 1.7 seconds, and without this the first
        visitor after a restart, and then one every six hours, would wait
        that long for the covers.

        It fetches the covers straight away, then again every `every`
        seconds, a while before the cached ones expire. If AniList doesn't
        answer, it tries again after `retry_after`. It runs in the background
        until the server stops (main.py starts and stops it). That's still
        only about five requests a day.
        """
        while True:
            wait = every
            try:
                await self.refresh_showcase()
            except Exception as err:
                log(logging.WARNING, "could not refresh the showcase covers",
                    err=repr(err), retry_in=f"{retry_after}s")
                wait = retry_after
            await asyncio.sleep(wait)


def search_cache_key(search: str, page: int, filters: SearchFilters = SearchFilters()) -> str:
    """The cache key for a search, e.g. "search:1:top:finished:Comedy,Romance:".

    Upper/lower case and extra spaces are ignored, so "One Piece" and
    "one  piece" share an entry (AniList's search ignores case too). The
    order genres were picked in is ignored too, so Romance + Comedy and
    Comedy + Romance share one. The search text comes last: it's the only
    part that can contain a ":", so it can never be mistaken for another
    part.
    """
    normalized = " ".join(search.split()).lower()
    genres = ",".join(sorted(filters.genres))
    return f"search:{page}:{filters.sort}:{filters.status}:{genres}:{normalized}"
