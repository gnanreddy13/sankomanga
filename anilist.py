"""The only place that talks to AniList.

Everything else in the app calls search_manga, get_manga or popular_manga
and never sees AniList's URL, its query language, or its raw HTTP
responses. That way, if AniList changes (or we switch data source), only
this file needs to change.

AniList's data comes back as plain dicts, exactly as AniList sends it
(fields it has no value for are None). Turning it into our own API shape
happens in api_responses.py.
"""

import asyncio
import datetime
import json
import time
from dataclasses import dataclass

import httpx

from config import APP_NAME
from ratelimit import TokenBucket, retry_after_seconds

ANILIST_URL = "https://graphql.anilist.co"

# The most we wait for a single AniList call, in seconds. AniList normally
# answers in well under a second, so 10s only kicks in when something is
# really wrong.
ANILIST_TIMEOUT = 10

# How much of a response we read (1 MB). Our largest real response is a few
# KB; the cap protects our memory if AniList ever sends something broken or
# huge.
MAX_ANILIST_RESPONSE_BYTES = 1 << 20

# How many results one search page returns.
SEARCH_PAGE_SIZE = 20

# How many covers the home page showcase gets: enough for two rows of 15
# different covers each, so no cover appears twice on the screen at once.
# Still a single request, cached for hours.
SHOWCASE_SIZE = 30

# How many calls we allow ourselves to make to AniList. AniList allows 30
# per minute right now (normally 90; their docs say the API is temporarily
# "degraded"), plus an unpublished burst limit. At most
# ANILIST_BURST + ANILIST_PER_MINUTE = 25 calls can happen in any one
# minute, which leaves a safety margin below 30. When AniList is back to
# 90/min, these can go up to about 70 and 10.
ANILIST_PER_MINUTE = 20
ANILIST_BURST = 5

# The longest a request waits for its turn to call AniList before we give
# up and answer 503. At 20 calls per minute a new turn frees up every 3
# seconds, so 3s lets one request queue up.
ANILIST_MAX_WAIT = 3

# How long we stop calling AniList after a 429 that doesn't say how long to
# wait. AniList's docs describe a 1-minute timeout.
ANILIST_DEFAULT_PAUSE = 60

# Added to every AniList query, so search and detail can never disagree
# about what counts as "Japanese manga, not adult". The argument names were
# confirmed against AniList's schema.
MANGA_FILTERS = 'type: MANGA, countryOfOrigin: "JP", format_in: [MANGA, ONE_SHOT], isAdult: false'

# The search filters, by the names our API uses (see docs/api-contract.md),
# and what each one means to AniList.

# The genres a search can be narrowed to: AniList's genre list
# (GenreCollection), minus two we never offer. Hentai is always adult, so
# isAdult: false already removes every such title. Ecchi isn't marked
# adult, but browsing it fills the page with fan-service covers; those
# titles can still be found by name. The same list is in
# web/static/js/filters.js: keep the two in step.
GENRES = [
    "Action", "Adventure", "Comedy", "Drama", "Fantasy", "Horror",
    "Mahou Shoujo", "Mecha", "Music", "Mystery", "Psychological", "Romance",
    "Sci-Fi", "Slice of Life", "Sports", "Supernatural", "Thriller",
]

# Our status names, and AniList's.
STATUSES = {
    "ongoing": "RELEASING",
    "finished": "FINISHED",
    "hiatus": "HIATUS",
    "upcoming": "NOT_YET_RELEASED",
    "cancelled": "CANCELLED",
}

# Our sort names, and AniList's. AniList sorts by the first, and uses the
# rest to order ties. "match" only makes sense with search text.
SORTS = {
    "match": ["SEARCH_MATCH"],
    "popular": ["POPULARITY_DESC"],
    "top": ["SCORE_DESC", "POPULARITY_DESC"],
    "trending": ["TRENDING_DESC", "POPULARITY_DESC"],
    "newest": ["START_DATE_DESC", "POPULARITY_DESC"],
}


@dataclass(frozen=True)
class SearchFilters:
    """What a search is narrowed to and sorted by, using our names above.
    Frozen (unchangeable), because the cache builds its keys from it."""
    genres: tuple[str, ...] = ()  # titles must have every one of these
    status: str = ""  # a key of STATUSES, or "" for any status
    sort: str = "match"  # a key of SORTS


# One page of search results. Every argument is optional: AniList ignores a
# variable that we leave out entirely. (Sending it as null is different:
# AniList reads "status: null" as "has no status", which matches almost
# nothing. So search_variables leaves out what isn't set.)
#   genre_in        titles with every listed genre (checked in the explorer)
#   startDate_...   only used by the "newest" sort, see search_variables
SEARCH_QUERY = """
query ($search: String, $genres: [String], $status: MediaStatus, $sort: [MediaSort],
       $startedAfter: FuzzyDateInt, $startedBefore: FuzzyDateInt, $page: Int, $perPage: Int) {
  Page(page: $page, perPage: $perPage) {
    pageInfo { hasNextPage }
    media(search: $search, genre_in: $genres, status: $status,
          startDate_greater: $startedAfter, startDate_lesser: $startedBefore,
          %s, sort: $sort) {
      id
      title { romaji english native }
      coverImage { large color }
      startDate { year }
      format
      status
      averageScore
    }
  }
}""" % MANGA_FILTERS

# One title by id. If the id is unknown, or the title fails our filters,
# AniList answers with HTTP 404.
DETAIL_QUERY = """
query ($id: Int) {
  Media(id: $id, %s) {
    id
    title { romaji english native }
    coverImage { extraLarge large color }
    startDate { year }
    format
    status
    chapters
    volumes
    averageScore
    genres
    description
    siteUrl
  }
}""" % MANGA_FILTERS

# The most popular titles, for the decorative covers on the home page.
# Ecchi is excluded here only (not in search), so the first thing visitors
# see is never fan-service art.
SHOWCASE_QUERY = """
query ($perPage: Int) {
  Page(page: 1, perPage: $perPage) {
    media(%s, genre_not_in: ["Ecchi"], sort: [POPULARITY_DESC]) {
      id
      title { romaji english native }
      coverImage { large extraLarge color }
    }
  }
}""" % MANGA_FILTERS


# These errors describe what went wrong in a way the HTTP handlers can act
# on, without knowing anything about AniList.

class NotFound(Exception):
    """The title doesn't exist or is excluded by our filters."""


class UpstreamUnavailable(Exception):
    """AniList is busy or unreachable (rate limit, timeout, connection
    failure). Trying again later may work."""


class UpstreamBad(Exception):
    """AniList answered, but the answer was broken (server error, unreadable
    JSON, or a GraphQL error)."""


class RateLimited(UpstreamUnavailable):
    """We can't call AniList right now.

    Either AniList answered 429 Too Many Requests (by_us is False), or our
    own limiter stopped the call before it was sent (by_us is True). It's a
    kind of UpstreamUnavailable, so code that doesn't care about the wait
    time can treat it like any other "unavailable" error.
    """

    def __init__(self, retry_after_seconds: int = 0, by_us: bool = False):
        self.retry_after_seconds = retry_after_seconds  # 0 if unknown
        self.by_us = by_us
        if by_us:
            reason = "holding back to stay under the rate limit"
        else:
            reason = "rate limited by AniList"
        super().__init__(f"anilist: {reason} (retry after {retry_after_seconds}s)")


@dataclass
class SearchPage:
    """One page of search results."""
    has_next_page: bool
    media: list[dict]


class AniListLimiter:
    """Decides when we may call AniList. One is shared by every request.

    It does two things:
      1. Spreads our calls out with a token bucket (ratelimit.py), so we
         never send more than AniList allows. A request whose turn is near
         waits for it; one whose turn is far off gets a 503 instead.
      2. After AniList answers 429, pauses ALL calls until AniList's
         Retry-After time has passed. AniList's docs say calls made during
         that timeout are refused too, so sending them would be wasted.
    """

    def __init__(self, now=time.monotonic, sleep=asyncio.sleep):
        # Replaceable in tests, so they control time instead of waiting.
        self.now = now
        self.sleep = sleep
        self.bucket = TokenBucket(ANILIST_BURST, ANILIST_PER_MINUTE, now())
        self.paused_until = 0.0

    async def wait(self) -> None:
        """Returns once it's our turn to call AniList.

        Raises RateLimited instead if the turn is too far away (or AniList
        told us to pause).
        """
        # Nothing between here and the sleep awaits, so no other request can
        # take a turn in between: no lock needed.
        now = self.now()
        if now < self.paused_until:
            raise RateLimited(retry_after_seconds(self.paused_until - now), by_us=True)

        wait, ok = self.bucket.reserve(now, ANILIST_MAX_WAIT)
        if not ok:
            raise RateLimited(retry_after_seconds(wait), by_us=True)
        if wait > 0:
            await self.sleep(wait)

    def pause(self, seconds: int) -> None:
        """Stops all AniList calls for the given number of seconds (or
        ANILIST_DEFAULT_PAUSE if AniList didn't say). It never shortens an
        existing pause."""
        duration = seconds if seconds > 0 else ANILIST_DEFAULT_PAUSE
        self.paused_until = max(self.paused_until, self.now() + duration)


class AniListClient:
    """Sends queries to AniList."""

    def __init__(self, url: str = ANILIST_URL, transport: httpx.AsyncBaseTransport | None = None):
        # url and transport can be changed so tests can talk to a fake
        # AniList instead of the real one.
        self.url = url
        self.http = httpx.AsyncClient(timeout=ANILIST_TIMEOUT, transport=transport)
        self.limiter = AniListLimiter()

    async def close(self) -> None:
        await self.http.aclose()

    async def search_manga(self, search: str, page: int, filters: SearchFilters = SearchFilters()) -> SearchPage:
        """One page of manga matching the search text (which may be empty)
        and the filters."""
        variables = search_variables(search, page, filters, datetime.date.today())
        data = await self.query(SEARCH_QUERY, variables)
        page_data = data["Page"]
        return SearchPage(
            has_next_page=page_data["pageInfo"]["hasNextPage"],
            media=page_data["media"],
        )

    async def get_manga(self, manga_id: int) -> dict:
        """One manga by its AniList id."""
        data = await self.query(DETAIL_QUERY, {"id": manga_id})
        # AniList normally answers 404 for a missing title (handled in
        # query), but if it ever sends 200 with "Media": null, treat it the
        # same way.
        if data.get("Media") is None:
            raise NotFound("anilist: not found")
        return data["Media"]

    async def popular_manga(self) -> list[dict]:
        """The most popular titles (minus ecchi) for the home page showcase."""
        data = await self.query(SHOWCASE_QUERY, {"perPage": SHOWCASE_SIZE})
        return data["Page"]["media"]

    async def query(self, query: str, variables: dict) -> dict:
        """Sends one GraphQL query to AniList and returns the "data" part of
        the answer. Every failure is raised as one of the errors above, so
        callers never have to look at HTTP details."""
        # Wait for our turn, so we stay under AniList's rate limit.
        await self.limiter.wait()

        try:
            # stream() lets us read the answer bit by bit, and stop at our
            # size cap instead of reading whatever AniList sends.
            async with self.http.stream(
                "POST", self.url,
                json={"query": query, "variables": variables},
                headers={"Accept": "application/json", "User-Agent": APP_NAME},
            ) as response:
                body = await read_at_most(response, MAX_ANILIST_RESPONSE_BYTES)
        except httpx.HTTPError as err:
            # Timeouts, DNS failures, refused or broken connections.
            raise UpstreamUnavailable(f"anilist: {err!r}") from err

        try:
            check_status(response)
        except RateLimited as err:
            # AniList says we've sent too many requests: stop all calls
            # until it says we may continue.
            self.limiter.pause(err.retry_after_seconds)
            raise

        try:
            envelope = json.loads(body)
        except ValueError as err:
            raise UpstreamBad(f"anilist: decoding response: {err}") from err
        # Every GraphQL answer has the useful part in "data", and anything
        # that went wrong listed in "errors".
        if envelope.get("errors"):
            raise UpstreamBad(f"anilist: graphql error: {envelope['errors'][0].get('message')}")
        if not isinstance(envelope.get("data"), dict):
            raise UpstreamBad("anilist: response has no data")
        return envelope["data"]


def search_variables(search: str, page: int, filters: SearchFilters, today: datetime.date) -> dict:
    """The variables for SEARCH_QUERY. Only what's set is included (see the
    note above SEARCH_QUERY about null)."""
    variables = {"page": page, "perPage": SEARCH_PAGE_SIZE, "sort": SORTS[filters.sort]}
    if search:
        variables["search"] = search
    if filters.genres:
        variables["genres"] = list(filters.genres)
    if filters.status:
        variables["status"] = STATUSES[filters.status]
    if filters.sort == "newest":
        # Sorted by start date alone, titles with no start date come first,
        # and then ones announced for next year. So "newest" only counts
        # titles that have a start date (after year 1000; AniList writes
        # dates as numbers like 20261209) and have started by today.
        # Upcoming titles have their own status filter.
        variables["startedAfter"] = 10000000
        variables["startedBefore"] = date_number(today + datetime.timedelta(days=1))
    return variables


def date_number(day: datetime.date) -> int:
    """A date the way AniList writes it in queries: 9 December 2026 is
    20261209."""
    return day.year * 10000 + day.month * 100 + day.day


async def read_at_most(response: httpx.Response, limit: int) -> bytes:
    """Reads a response's body, but no more than limit bytes of it."""
    body = b""
    async for chunk in response.aiter_bytes():
        body += chunk
        if len(body) >= limit:
            return body[:limit]
    return body


def check_status(response: httpx.Response) -> None:
    """Raises one of our errors for any HTTP status other than 200 OK."""
    if response.status_code == 200:
        return
    if response.status_code == 404:
        raise NotFound("anilist: not found")
    if response.status_code == 429:
        raise RateLimited(parse_retry_after(response.headers.get("Retry-After", "")))
    raise UpstreamBad(f"anilist: status {response.status_code}")


def parse_retry_after(header: str) -> int:
    """AniList's Retry-After header, which is a number of seconds (e.g.
    "30"). Returns 0 if it's missing or not a positive whole number."""
    return int(header) if header.isascii() and header.isdigit() else 0
