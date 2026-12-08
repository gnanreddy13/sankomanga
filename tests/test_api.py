"""Tests for api.py, through the whole app."""

from urllib.parse import quote

import pytest

from anilist import NotFound, RateLimited, SearchFilters, SearchPage, UpstreamBad, UpstreamUnavailable
from conftest import FakeSource, assert_json, serve


@pytest.mark.parametrize("method, path, status, body", [
    pytest.param("GET", "/api/health", 200, '{"status":"ok"}', id="health check"),
    pytest.param("POST", "/api/health", 405, '{"error":"method not allowed"}', id="health check with wrong method"),
    pytest.param("DELETE", "/api/search?q=x", 405, '{"error":"method not allowed"}', id="search with wrong method"),
    pytest.param("GET", "/api/does-not-exist", 404, '{"error":"not found"}', id="unknown api path"),
    pytest.param("GET", "/api/manga/", 404, '{"error":"not found"}', id="manga with no id"),
])
def test_health_and_unknown_routes(method, path, status, body):
    assert_json(serve(FakeSource(), method, path), status, body)


def test_search_success():
    source = FakeSource(search_result=SearchPage(has_next_page=True, media=[
        {
            "id": 30013,
            "title": {"romaji": "ONE PIECE", "english": "One Piece", "native": "ONE PIECE"},
            "coverImage": {"large": "https://example.com/medium/op.jpg", "color": "#f1935d"},
            "startDate": {"year": 1997},
            "format": "MANGA",
            "status": "RELEASING",
            "averageScore": 91,
        },
        {
            # A sparse one-shot: no English title, colour, status, or score.
            "id": 94261,
            "title": {"romaji": "Android wa Furimukanai", "native": "アンドロイドはふり向かない"},
            "coverImage": {"large": "https://example.com/medium/a.jpg"},
            "startDate": {"year": 2002},
            "format": "ONE_SHOT",
        },
    ]))

    # "%20" is a space: the query should arrive trimmed.
    response = serve(source, "GET", "/api/search?q=%20one%20piece%20&page=2")

    assert_json(response, 200, """{
        "query": "one piece",
        "genres": [],
        "status": null,
        "sort": "match",
        "page": 2,
        "hasNextPage": true,
        "results": [
            {"id": 30013, "title": "ONE PIECE", "coverUrl": "https://example.com/medium/op.jpg",
             "coverColor": "#f1935d", "year": 1997, "format": "Manga", "status": "Ongoing", "score": 9.1},
            {"id": 94261, "title": "Android wa Furimukanai", "coverUrl": "https://example.com/medium/a.jpg",
             "coverColor": null, "year": 2002, "format": "One Shot", "status": null, "score": null}
        ]
    }""")
    assert (source.got_search, source.got_page) == ("one piece", 2)


def test_search_no_results():
    # No results is a normal 200 with an empty list, not an error.
    response = serve(FakeSource(), "GET", "/api/search?q=xqzv")
    assert_json(response, 200, '{"query":"xqzv","genres":[],"status":null,"sort":"match",'
                                '"page":1,"hasNextPage":false,"results":[]}')


def test_browse_with_filters():
    """No query, only filters: browsing. Romance picked twice counts once,
    genres come back in alphabetical order, and with no sort chosen it's
    the most popular first."""
    source = FakeSource()
    response = serve(source, "GET", "/api/search?genre=Romance&genre=Comedy&genre=Romance&status=finished")

    assert_json(response, 200, '{"query":"","genres":["Comedy","Romance"],"status":"finished",'
                                '"sort":"popular","page":1,"hasNextPage":false,"results":[]}')
    assert source.got_search == ""
    assert source.got_filters == SearchFilters(genres=("Comedy", "Romance"), status="finished", sort="popular")


@pytest.mark.parametrize("query, want", [
    pytest.param("q=berserk", SearchFilters(sort="match"), id="a search: best match first"),
    pytest.param("q=berserk&sort=top", SearchFilters(sort="top"), id="a search, sorted by score"),
    pytest.param("sort=trending", SearchFilters(sort="trending"), id="only a sort: all manga, trending first"),
    pytest.param("genre=Slice%20of%20Life", SearchFilters(genres=("Slice of Life",), sort="popular"),
                 id="a genre with spaces"),
    pytest.param("q=&genre=Sports", SearchFilters(genres=("Sports",), sort="popular"), id="empty q with a genre"),
])
def test_search_filters(query, want):
    source = FakeSource()
    assert serve(source, "GET", "/api/search?" + query).status_code == 200
    assert source.got_filters == want


EMPTY_QUERY = '{"error":"query must not be empty, or choose a filter"}'
LONG_QUERY = '{"error":"query must be at most 100 characters"}'
BAD_PAGE = '{"error":"page must be a whole number from 1 to 50"}'


@pytest.mark.parametrize("query, status, error", [
    pytest.param("", 400, EMPTY_QUERY, id="missing q"),
    pytest.param("q=", 400, EMPTY_QUERY, id="empty q"),
    pytest.param("q=%20%20%20", 400, EMPTY_QUERY, id="only spaces"),
    pytest.param("q=" + "a" * 101, 400, LONG_QUERY, id="101 characters"),
    pytest.param("q=" + "a" * 100, 200, None, id="100 characters"),
    # 100 Japanese characters are 300 bytes, but still only 100 characters.
    pytest.param("q=" + quote("漫" * 100), 200, None, id="100 Japanese characters"),
    pytest.param("q=x&page=0", 400, BAD_PAGE, id="page 0"),
    pytest.param("q=x&page=51", 400, BAD_PAGE, id="page 51"),
    pytest.param("q=x&page=50", 200, None, id="page 50"),
    pytest.param("q=x&page=abc", 400, BAD_PAGE, id="page not a number"),
    pytest.param("q=x&page=1.5", 400, BAD_PAGE, id="page with decimals"),
    pytest.param("genre=Ecchi", 400, '{"error":"unknown genre: Ecchi"}', id="genre we don't offer"),
    pytest.param("genre=Hentai", 400, '{"error":"unknown genre: Hentai"}', id="adult genre"),
    pytest.param("genre=romance", 400, '{"error":"unknown genre: romance"}', id="genre in the wrong case"),
    pytest.param("status=paused", 400,
                 '{"error":"status must be one of: ongoing, finished, hiatus, upcoming, cancelled"}', id="unknown status"),
    pytest.param("sort=random", 400,
                 '{"error":"sort must be one of: match, popular, top, trending, newest"}', id="unknown sort"),
    pytest.param("genre=Romance&sort=match", 400, '{"error":"sort match needs a query"}', id="best match with no query"),
])
def test_search_validation(query, status, error):
    source = FakeSource()
    response = serve(source, "GET", "/api/search?" + query)

    if error is None:
        assert response.status_code == status
        return
    assert_json(response, status, error)
    # A rejected request must never reach AniList.
    assert source.got_search is None


def test_manga_detail_success():
    source = FakeSource(media={
        "id": 53390,
        "title": {"romaji": "Shingeki no Kyojin", "english": "Attack on Titan", "native": "進撃の巨人"},
        "coverImage": {"extraLarge": "https://example.com/large/aot.jpg",
                       "large": "https://example.com/medium/aot.jpg", "color": "#d6431a"},
        "startDate": {"year": 2009},
        "format": "MANGA",
        "status": "FINISHED",
        "chapters": 141,
        "volumes": 34,
        "averageScore": 84,
        "genres": ["Action", "Drama", "Fantasy", "Mystery"],
        "description": "Paragraph one...\n<br><br>\n<i>Paragraph two...</i>\n<br><br>\n(Source: Kodansha USA)"
                       "\n<br><br>\n<i>Note: Includes two extra chapters.</i>",
        "siteUrl": "https://anilist.co/manga/53390",
    })

    response = serve(source, "GET", "/api/manga/53390")

    # This is the example detail response from docs/api-contract.md.
    assert_json(response, 200, """{
        "id": 53390, "title": "Shingeki no Kyojin", "subtitle": "Attack on Titan",
        "format": "Manga", "status": "Finished", "year": 2009,
        "chapters": 141, "volumes": 34, "score": 8.4,
        "genres": ["Action", "Drama", "Fantasy", "Mystery"],
        "synopsis": ["Paragraph one...", "Paragraph two..."],
        "notes": ["Includes two extra chapters."],
        "coverUrl": "https://example.com/large/aot.jpg", "coverUrlSmall": "https://example.com/medium/aot.jpg",
        "coverColor": "#d6431a",
        "url": "https://anilist.co/manga/53390"
    }""")
    assert source.got_id == 53390


def test_manga_detail_nulls():
    # A sparse, ongoing title: almost everything AniList can leave out is missing.
    source = FakeSource(media={
        "id": 32688,
        "title": {"romaji": "Karappo na Bokutachi"},
        "format": "MANGA",
        "status": "RELEASING",
        "siteUrl": "https://anilist.co/manga/32688",
    })

    response = serve(source, "GET", "/api/manga/32688")

    # Every key is present; missing values are null and missing lists are [].
    assert_json(response, 200, """{
        "id": 32688, "title": "Karappo na Bokutachi", "subtitle": null,
        "format": "Manga", "status": "Ongoing", "year": null,
        "chapters": null, "volumes": null, "score": null,
        "genres": [], "synopsis": [], "notes": [],
        "coverUrl": null, "coverUrlSmall": null, "coverColor": null,
        "url": "https://anilist.co/manga/32688"
    }""")


def test_manga_detail_unknown_status_is_logged(caplog):
    source = FakeSource(media={"id": 1, "title": {"romaji": "X"}, "format": "MANGA", "status": "SOMETHING_NEW"})

    response = serve(source, "GET", "/api/manga/1")

    assert response.json()["status"] is None
    assert "unknown AniList status" in caplog.text


@pytest.mark.parametrize("manga_id", ["abc", "0", "-5", "1.5", "99999999999"])
def test_manga_detail_invalid_id(manga_id):
    source = FakeSource()
    response = serve(source, "GET", "/api/manga/" + manga_id)

    assert_json(response, 400, '{"error":"invalid id"}')
    assert source.got_id is None, "the source must not be called for an invalid id"


def test_showcase():
    source = FakeSource(popular=[
        {
            "id": 105778,
            "title": {"romaji": "Chainsaw Man"},
            "coverImage": {"large": "https://example.com/medium/csm.jpg",
                           "extraLarge": "https://example.com/large/csm.jpg", "color": "#f1c90d"},
        },
        # No cover image: skipped, since the showcase only shows covers.
        {"id": 1, "title": {"romaji": "No Cover"}},
        # No extra-large image: the normal one is used for both sizes.
        {"id": 74347, "title": {"romaji": "One Punch-Man"},
         "coverImage": {"large": "https://example.com/medium/opm.jpg"}},
    ])

    response = serve(source, "GET", "/api/showcase")

    assert_json(response, 200, """{"covers": [
        {"id": 105778, "title": "Chainsaw Man", "coverUrl": "https://example.com/medium/csm.jpg",
         "coverUrl2x": "https://example.com/large/csm.jpg", "coverColor": "#f1c90d"},
        {"id": 74347, "title": "One Punch-Man", "coverUrl": "https://example.com/medium/opm.jpg",
         "coverUrl2x": "https://example.com/medium/opm.jpg", "coverColor": null}
    ]}""")
    assert response.headers["Cache-Control"] == "public, max-age=3600"


def test_showcase_empty():
    assert_json(serve(FakeSource(), "GET", "/api/showcase"), 200, '{"covers":[]}')


@pytest.mark.parametrize("source, path, want", [
    pytest.param(FakeSource(), "/api/search?q=x", "public, max-age=300", id="search success"),
    pytest.param(FakeSource(), "/api/manga/1", "public, max-age=300", id="detail success"),
    pytest.param(FakeSource(error=NotFound()), "/api/manga/1", "no-store", id="not found"),
    pytest.param(FakeSource(error=UpstreamUnavailable()), "/api/search?q=x", "no-store", id="upstream unavailable"),
    pytest.param(FakeSource(), "/api/search?q=", "no-store", id="bad input"),
    pytest.param(FakeSource(), "/api/health", "no-store", id="health"),
    pytest.param(FakeSource(), "/api/nope", "no-store", id="unknown path"),
])
def test_cache_control_headers(source, path, want):
    assert serve(source, "GET", path).headers["Cache-Control"] == want


UNAVAILABLE = '{"error":"upstream service unavailable, try again shortly"}'

UPSTREAM_ERRORS = [
    ("not found", NotFound(), 404, '{"error":"manga not found"}', None),
    ("rate limited with wait", RateLimited(30), 503, UNAVAILABLE, "30"),
    ("rate limited without wait", RateLimited(), 503, UNAVAILABLE, None),
    ("unavailable", UpstreamUnavailable("timeout"), 503, UNAVAILABLE, None),
    ("bad response", UpstreamBad("status 500"), 502, '{"error":"upstream service error"}', None),
    ("unexpected", ValueError("something odd"), 500, '{"error":"internal error"}', None),
]


@pytest.mark.parametrize("name, error, status, body, retry_after, path", [
    pytest.param(*case, path, id=f"{case[0]} {path}")
    for case in UPSTREAM_ERRORS
    for path in ("/api/manga/1", "/api/search?q=x", "/api/showcase")
    # The showcase can't be "not found".
    if not (path == "/api/showcase" and case[0] == "not found")
])
def test_upstream_errors(name, error, status, body, retry_after, path):
    """Each kind of error from the manga source becomes the right status and
    message, for every endpoint."""
    response = serve(FakeSource(error=error), "GET", path)

    assert_json(response, status, body)
    assert response.headers.get("Retry-After") == retry_after
