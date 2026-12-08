"""Tests for anilist.py.

These tests never contact the real AniList. Each one gives the client a
fake AniList (httpx.MockTransport) that answers with a canned response.
That keeps tests fast, repeatable, and free of AniList's rate limit.

asyncio.run(...) runs one piece of async code to the end, so plain test
functions can call the client's async methods.
"""

import asyncio
import datetime
import json

import httpx
import pytest

from anilist import (ANILIST_BURST, ANILIST_DEFAULT_PAUSE, ANILIST_PER_MINUTE, MANGA_FILTERS,
                     AniListClient, AniListLimiter, NotFound, RateLimited, SearchFilters, UpstreamBad,
                     UpstreamUnavailable, parse_retry_after, search_variables)
from ratelimit import TokenBucket


def fake_anilist(handler) -> AniListClient:
    """A client whose requests all go to handler instead of AniList."""
    return AniListClient(url="https://anilist.test", transport=httpx.MockTransport(handler))


def respond_with(status: int, body: str, headers: dict | None = None):
    """A fake AniList that always sends the given status and body."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text=body, headers=headers)
    return handler


def record_and_respond(sent: list, body: str):
    """A fake AniList that remembers each request it gets in sent, then
    answers with body."""
    def handler(request: httpx.Request) -> httpx.Response:
        sent.append({"method": request.method, "body": json.loads(request.content)})
        return httpx.Response(200, text=body)
    return handler


def test_search_manga_success():
    # Trimmed from a real AniList response, including nulls.
    body = """{"data":{"Page":{
        "pageInfo":{"hasNextPage":true},
        "media":[
            {"id":30013,"title":{"romaji":"ONE PIECE","english":"One Piece","native":"ONE PIECE"},
             "coverImage":{"large":"https://example.com/medium/op.jpg","color":"#f1935d"},
             "startDate":{"year":1997},"format":"MANGA","averageScore":91},
            {"id":94261,"title":{"romaji":"Android wa Furimukanai","english":null,"native":"アンドロイドはふり向かない"},
             "coverImage":{"large":"https://example.com/medium/a.jpg","color":null},
             "startDate":{"year":2002},"format":"ONE_SHOT","averageScore":null}
        ]}}}"""
    sent = []
    client = fake_anilist(record_and_respond(sent, body))

    result = asyncio.run(client.search_manga("one piece", 2))

    # What we sent to AniList.
    request = sent[0]
    assert request["method"] == "POST"
    assert MANGA_FILTERS in request["body"]["query"]
    # The results page's summary ("2 ongoing") needs each result's status.
    assert "status" in request["body"]["query"]
    assert request["body"]["variables"] == {"search": "one piece", "page": 2, "perPage": 20, "sort": ["SEARCH_MATCH"]}

    # What we got back.
    assert result.has_next_page is True
    assert len(result.media) == 2
    first, second = result.media
    assert (first["id"], first["title"]["romaji"], first["averageScore"], first["startDate"]["year"]) == \
        (30013, "ONE PIECE", 91, 1997)
    assert second["title"]["english"] is None
    assert second["coverImage"]["color"] is None
    assert second["averageScore"] is None


def test_search_manga_no_results():
    client = fake_anilist(respond_with(200, '{"data":{"Page":{"pageInfo":{"hasNextPage":false},"media":[]}}}'))

    result = asyncio.run(client.search_manga("xqzv", 1))

    assert result.media == []
    assert result.has_next_page is False


@pytest.mark.parametrize("search, filters, today, want", [
    pytest.param("berserk", SearchFilters(), datetime.date(2026, 12, 9),
                 {"search": "berserk", "page": 1, "perPage": 20, "sort": ["SEARCH_MATCH"]},
                 id="plain search: best match"),
    pytest.param("", SearchFilters(genres=("Comedy", "Romance"), status="finished", sort="top"),
                 datetime.date(2026, 12, 9),
                 {"page": 1, "perPage": 20, "genres": ["Comedy", "Romance"], "status": "FINISHED",
                  "sort": ["SCORE_DESC", "POPULARITY_DESC"]},
                 id="browsing: no search key at all, our names become AniList's"),
    pytest.param("", SearchFilters(status="upcoming", sort="popular"), datetime.date(2026, 12, 9),
                 {"page": 1, "perPage": 20, "status": "NOT_YET_RELEASED", "sort": ["POPULARITY_DESC"]},
                 id="no genres: no genres key (an empty list would match nothing)"),
    pytest.param("", SearchFilters(sort="newest"), datetime.date(2026, 12, 31),
                 {"page": 1, "perPage": 20, "sort": ["START_DATE_DESC", "POPULARITY_DESC"],
                  "startedAfter": 10000000, "startedBefore": 20270101},
                 id="newest: only titles with a start date, started by today"),
])
def test_search_variables(search, filters, today, want):
    assert search_variables(search, 1, filters, today) == want


def test_get_manga_success():
    # Trimmed from AniList's real answer for Attack on Titan.
    body = """{"data":{"Media":{
        "id":53390,
        "title":{"romaji":"Shingeki no Kyojin","english":"Attack on Titan","native":"進撃の巨人"},
        "coverImage":{"extraLarge":"https://example.com/large/aot.jpg","color":"#d6431a"},
        "startDate":{"year":2009},"format":"MANGA","status":"FINISHED",
        "chapters":141,"volumes":34,"averageScore":84,
        "genres":["Action","Drama","Fantasy","Mystery"],
        "description":"In this post-apocalyptic sci-fi story...<br><br>(Source: Kodansha USA)",
        "siteUrl":"https://anilist.co/manga/53390"}}}"""
    sent = []
    client = fake_anilist(record_and_respond(sent, body))

    media = asyncio.run(client.get_manga(53390))

    assert MANGA_FILTERS in sent[0]["body"]["query"]
    assert sent[0]["body"]["variables"] == {"id": 53390}
    assert media["id"] == 53390
    assert media["status"] == "FINISHED"
    assert media["chapters"] == 141
    assert media["coverImage"]["extraLarge"] == "https://example.com/large/aot.jpg"
    assert len(media["genres"]) == 4
    assert media["siteUrl"] == "https://anilist.co/manga/53390"


@pytest.mark.parametrize("handler, want_error", [
    pytest.param(respond_with(404, '{"errors":[{"message":"Not Found.","status":404}],"data":{"Media":null}}'),
                 NotFound, id="unknown or filtered title (real AniList 404 body)"),
    pytest.param(respond_with(200, '{"data":{"Media":null}}'), NotFound, id="200 with null media"),
    pytest.param(respond_with(429, '{"data":null,"errors":[{"message":"Too Many Requests.","status":429}]}'),
                 UpstreamUnavailable, id="rate limited"),
    pytest.param(respond_with(500, "oops"), UpstreamBad, id="server error"),
    pytest.param(respond_with(200, '{"data":null,"errors":[{"message":"Syntax Error"}]}'),
                 UpstreamBad, id="graphql error inside a 200"),
    pytest.param(respond_with(200, "<html>not json</html>"), UpstreamBad, id="unreadable JSON"),
])
def test_anilist_errors(handler, want_error):
    """Every kind of AniList failure turns into the right one of our errors."""
    client = fake_anilist(handler)
    with pytest.raises(want_error):
        asyncio.run(client.get_manga(1))


def test_rate_limited_carries_retry_after():
    client = fake_anilist(respond_with(429, "", headers={"Retry-After": "30"}))

    with pytest.raises(RateLimited) as caught:
        asyncio.run(client.get_manga(1))

    assert caught.value.retry_after_seconds == 30


def test_timeout():
    # The fake AniList behaves like one that never answers in time.
    def never_answers(request):
        raise httpx.ReadTimeout("timed out", request=request)

    client = fake_anilist(never_answers)

    with pytest.raises(UpstreamUnavailable):
        asyncio.run(client.get_manga(1))


@pytest.mark.parametrize("header, want", [
    ("30", 30),
    ("0", 0),
    ("", 0),     # header missing
    ("abc", 0),  # not a number
    ("-5", 0),   # negative makes no sense
])
def test_parse_retry_after(header, want):
    assert parse_retry_after(header) == want


def make_limiter(clock, advance_on_sleep: bool):
    """A limiter with a fake clock. Its sleep doesn't really wait: it records
    the wait and, if advance_on_sleep is true, moves the clock forward by it
    (as if the request had waited its turn)."""
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        if advance_on_sleep:
            clock.advance(seconds)

    limiter = AniListLimiter(now=clock.now, sleep=fake_sleep)
    limiter.bucket = TokenBucket(ANILIST_BURST, ANILIST_PER_MINUTE, clock.now())
    return limiter, sleeps


def test_limiter_burst_then_spaces_calls(clock):
    limiter, sleeps = make_limiter(clock, advance_on_sleep=True)

    for _ in range(ANILIST_BURST + 3):
        asyncio.run(limiter.wait())

    # The first 5 go straight through; each one after that waits ~3s.
    assert len(sleeps) == 3
    assert sleeps == pytest.approx([3, 3, 3], abs=0.001)


def test_limiter_refuses_when_turn_is_too_far_away(clock):
    # The clock doesn't move: this is like many requests arriving at once.
    limiter, _ = make_limiter(clock, advance_on_sleep=False)

    for _ in range(ANILIST_BURST):
        asyncio.run(limiter.wait())
    # 6th: next turn is 3s away, within ANILIST_MAX_WAIT, so it waits.
    asyncio.run(limiter.wait())

    # 7th: its turn would be 6s away, too long: refused with Retry-After.
    with pytest.raises(RateLimited) as caught:
        asyncio.run(limiter.wait())
    assert caught.value.by_us is True
    assert caught.value.retry_after_seconds == 6
    # It counts as "unavailable", so the handler answers 503.
    assert isinstance(caught.value, UpstreamUnavailable)


def test_limiter_pause(clock):
    limiter, _ = make_limiter(clock, advance_on_sleep=False)

    limiter.pause(30)
    limiter.pause(10)  # a shorter pause must not cut the longer one short

    clock.advance(29)
    with pytest.raises(RateLimited) as caught:
        asyncio.run(limiter.wait())
    assert caught.value.retry_after_seconds == 1

    clock.advance(1)
    asyncio.run(limiter.wait())  # the pause is over: no error


def test_limiter_pause_without_retry_after(clock):
    limiter, _ = make_limiter(clock, advance_on_sleep=False)

    limiter.pause(0)  # AniList didn't say how long: pause the default minute

    clock.advance(ANILIST_DEFAULT_PAUSE - 1)
    with pytest.raises(RateLimited):
        asyncio.run(limiter.wait())

    clock.advance(1)
    asyncio.run(limiter.wait())


def test_client_pauses_after_anilist_429():
    """The whole client: after AniList answers 429, the next call is stopped
    by us and never reaches AniList."""
    calls = []

    def always_429(request):
        calls.append(request)
        return httpx.Response(429, headers={"Retry-After": "30"})

    client = fake_anilist(always_429)

    with pytest.raises(RateLimited) as first:
        asyncio.run(client.get_manga(1))
    assert first.value.by_us is False  # AniList's own 429

    with pytest.raises(RateLimited) as second:
        asyncio.run(client.get_manga(2))
    assert second.value.by_us is True  # held back by us
    assert second.value.retry_after_seconds >= 29

    assert len(calls) == 1, "the second call must be held back"


def test_popular_manga_success():
    body = """{"data":{"Page":{"media":[
        {"id":105778,"title":{"romaji":"Chainsaw Man"},"coverImage":{"large":"https://example.com/medium/csm.jpg","extraLarge":"https://example.com/large/csm.jpg","color":"#f1c90d"}},
        {"id":101517,"title":{"romaji":"Jujutsu Kaisen"},"coverImage":{"large":"https://example.com/medium/jjk.jpg","extraLarge":"https://example.com/large/jjk.jpg","color":"#e4a15d"}}
    ]}}}"""
    sent = []
    client = fake_anilist(record_and_respond(sent, body))

    popular = asyncio.run(client.popular_manga())

    query = sent[0]["body"]["query"]
    for want in (MANGA_FILTERS, 'genre_not_in: ["Ecchi"]', "POPULARITY_DESC"):
        assert want in query
    assert sent[0]["body"]["variables"] == {"perPage": 30}

    assert len(popular) == 2
    assert popular[0]["id"] == 105778
    assert popular[1]["coverImage"]["large"] == "https://example.com/medium/jjk.jpg"
    assert popular[1]["coverImage"]["extraLarge"] == "https://example.com/large/jjk.jpg"
