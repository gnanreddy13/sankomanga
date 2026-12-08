"""Tests for pages.py (the website) and config.site_url."""

import pytest
from fastapi.testclient import TestClient

import config
from conftest import FakeSource, assert_json, serve
from main import create_app


@pytest.mark.parametrize("method, path, status, content_type, body_has", [
    pytest.param("GET", "/", 200, "text/html", 'action="/search"', id="home page"),
    pytest.param("GET", "/search?q=berserk", 200, "text/html", "search.js", id="results page"),
    pytest.param("GET", "/static/js/search.js", 200, "text/javascript", "renderResults", id="results script"),
    pytest.param("GET", "/manga/53390", 200, "text/html", "manga.js", id="title page"),
    # Unusual ids still get the page; manga.js then shows "not found".
    pytest.param("GET", "/manga/abc", 200, "text/html", "manga.js", id="title page with odd id"),
    pytest.param("GET", "/static/js/manga.js", 200, "text/javascript", "renderTitle", id="title script"),
    pytest.param("GET", "/static/css/base.css", 200, "text/css", "--bg", id="shared stylesheet"),
    pytest.param("GET", "/static/css/home.css", 200, "text/css", ".volume-cover", id="home stylesheet"),
    pytest.param("GET", "/static/css/results.css", 200, "text/css", ".results-grid", id="results stylesheet"),
    pytest.param("GET", "/static/css/title.css", 200, "text/css", ".title-cover", id="title stylesheet"),
    pytest.param("GET", "/static/css/style.css", 404, "text/html", "Page not found", id="old stylesheet is gone"),
    pytest.param("GET", "/static/js/home.js", 200, "text/javascript", "createVolume", id="home script"),
    pytest.param("GET", "/static/js/config.js", 200, "text/javascript", "APP_NAME", id="config script"),
    pytest.param("GET", "/static/js/search-overlay.js", 200, "text/javascript", "setUpSearchOverlay",
                 id="search overlay script"),
    pytest.param("GET", "/static/js/wordmark.js", 200, "text/javascript", "setUpWordmark", id="wordmark script"),
    pytest.param("GET", "/static/js/", 404, "text/html", "Page not found", id="no folder listings"),
    pytest.param("GET", "/static/nope.css", 404, "text/html", "Page not found", id="missing static file"),
    pytest.param("GET", "/static/../main.py", 404, "text/html", "Page not found", id="no way out of web/static"),
    # Unknown addresses get the styled "Page not found" page, with a 404.
    pytest.param("GET", "/nope", 404, "text/html", "Page not found", id="unknown page"),
    pytest.param("GET", "/a/b/c", 404, "text/html", "Page not found", id="unknown nested page"),
    # Not a page of the site either (browsers never POST here).
    pytest.param("POST", "/", 404, "text/html", "Page not found", id="home with wrong method"),
])
def test_web_routes(method, path, status, content_type, body_has):
    response = serve(FakeSource(), method, path)

    assert response.status_code == status
    assert response.headers["content-type"].startswith(content_type)
    assert body_has in response.text
    if status == 200:
        assert response.headers["Cache-Control"] == "no-cache"


def test_favicon():
    response = serve(FakeSource(), "GET", "/favicon.ico")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/svg+xml"
    assert response.text.startswith("<svg")


def test_api_still_json():
    """Adding the website routes didn't change how unknown API paths are
    answered."""
    assert_json(serve(FakeSource(), "GET", "/api/nope"), 404, '{"error":"not found"}')


def test_page_placeholders_filled(monkeypatch):
    """The pages' placeholders are filled in by the server, so apps that
    don't run JavaScript (link previews) see the real name and address."""
    monkeypatch.setenv("SITE_URL", "https://example.test/")
    monkeypatch.delenv("RAILWAY_PUBLIC_DOMAIN", raising=False)

    for path in ("/", "/search?q=one", "/manga/1", "/nope"):
        assert "{{" not in serve(FakeSource(), "GET", path).text, f"{path} still has a placeholder"

    home = serve(FakeSource(), "GET", "/").text
    for want in (
        f"<title>{config.APP_NAME}</title>",
        f'<meta property="og:title" content="{config.APP_NAME}">',
        # The trailing "/" of SITE_URL is dropped, so there's no "//".
        '<meta property="og:image" content="https://example.test/og-image.png">',
        '<link rel="apple-touch-icon" href="/apple-touch-icon.png">',
    ):
        assert want in home


@pytest.mark.parametrize("site_url, railway_domain, want", [
    pytest.param("https://sankomanga.example/", "app.up.railway.app", "https://sankomanga.example",
                 id="SITE_URL wins"),
    pytest.param("", "app.up.railway.app", "https://app.up.railway.app", id="Railway's address"),
    pytest.param("", "", "", id="running locally"),
])
def test_site_url(monkeypatch, site_url, railway_domain, want):
    monkeypatch.setenv("SITE_URL", site_url)
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", railway_domain)
    assert config.site_url() == want


@pytest.mark.parametrize("path", ["/apple-touch-icon.png", "/og-image.png"])
def test_images(path):
    """The images browsers and apps ask for on their own."""
    response = serve(FakeSource(), "GET", path)

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    # Every PNG file starts with these eight bytes.
    assert response.content.startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.parametrize("path", ["/", "/search", "/manga/53390", "/static/css/base.css", "/static/js/home.js"])
def test_repeat_visits_not_modified(path):
    """Pages and files carry an ETag, and a browser sending it back gets
    "304 Not Modified" (no body) instead of the whole thing again."""
    client = TestClient(create_app(FakeSource()))

    first = client.get(path)
    etag = first.headers.get("ETag")
    assert first.status_code == 200
    assert etag

    second = client.get(path, headers={"If-None-Match": etag})
    assert second.status_code == 304
    assert second.content == b""


PRELOAD_53390 = '<link rel="preload" href="/api/manga/53390" as="fetch" crossorigin>'


@pytest.mark.parametrize("path, has_preload", [
    pytest.param("/manga/53390", True, id="a normal id: the data is fetched straight away"),
    pytest.param("/manga/abc", False, id="not a number: no link"),
    pytest.param("/manga/0", False, id="an id the API rejects: no link"),
    pytest.param("/manga/053390", False, id="an oddly written id: no link (it wouldn't match manga.js)"),
])
def test_title_page_preloads_its_data(path, has_preload):
    page = serve(FakeSource(), "GET", path).text

    if has_preload:
        assert PRELOAD_53390 in page
    else:
        assert "/api/manga/" not in page
    assert "{{DATA_PRELOAD}}" not in page  # the placeholder is always filled


def test_title_pages_differ_per_id():
    """Each title's page names its own data, so each has its own ETag: a
    browser can't reuse one title's page for another."""
    client = TestClient(create_app(FakeSource()))
    assert client.get("/manga/1").headers["ETag"] != client.get("/manga/2").headers["ETag"]
