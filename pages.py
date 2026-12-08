"""Serves the website itself: the HTML pages, CSS and JavaScript in web/.

They're served by the same server as the API, so the browser sees one site
and no CORS setup is needed.

Every file is read once, when the server starts, and kept in memory. The
files are small (the whole site is under 200 KB), and this way each visit
is answered without touching the disk.
"""

import hashlib
import mimetypes
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import Response

import config
from api import parse_id

WEB_FOLDER = Path(__file__).parent / "web"

# Browsers must check with us before reusing a page or file, so a new
# version always shows up straight away. That check is cheap: each page and
# file carries an ETag (a fingerprint of its contents, see content_etag),
# the browser sends it back, and if nothing changed we answer "304 Not
# Modified" with no body, instead of sending the whole file again.
CACHE_SITE = "no-cache"

# The tab icon, the home-screen icon and the link preview picture rarely
# change, so browsers may keep them for a day instead of asking for them on
# every page.
CACHE_IMAGE = "public, max-age=86400"


class SiteFile:
    """One file of the site, ready to send."""

    def __init__(self, content: bytes, content_type: str):
        self.content = content
        self.content_type = content_type
        self.etag = content_etag(content)


def content_etag(content: bytes) -> str:
    """An ETag for some content: a short fingerprint (the start of its
    SHA-256 hash) that changes whenever the content does.

    It's marked weak (W/) because responses may be sent gzipped, and a weak
    ETag means "the same content", whatever the encoding.
    """
    return 'W/"' + hashlib.sha256(content).hexdigest()[:16] + '"'


def content_type_for(path: Path) -> str:
    """The Content-Type for a file, from its extension (".css" -> text/css)."""
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if content_type.startswith("text/"):
        content_type += "; charset=utf-8"
    return content_type


def fill_placeholders(page: bytes) -> bytes:
    """Fills in the two placeholders the HTML pages use where they can't rely
    on JavaScript (link previews are read by apps that don't run it):
    {{APP_NAME}} and {{SITE_URL}} (see site_url in config.py)."""
    page = page.replace(b"{{APP_NAME}}", config.APP_NAME.encode())
    page = page.replace(b"{{SITE_URL}}", config.site_url().encode())
    return page


def load_page(name: str) -> SiteFile:
    """One HTML page, with its placeholders filled in."""
    page = fill_placeholders((WEB_FOLDER / name).read_bytes())
    return SiteFile(page, "text/html; charset=utf-8")


def load_static_files() -> dict[str, SiteFile]:
    """Every file under web/static/, keyed by its path ("css/base.css")."""
    static = WEB_FOLDER / "static"
    return {
        path.relative_to(static).as_posix(): SiteFile(path.read_bytes(), content_type_for(path))
        for path in static.rglob("*") if path.is_file()
    }


def send(request: Request, file: SiteFile, status: int = 200) -> Response:
    """Sends a page or file, or "304 Not Modified" if the browser already has
    this exact version (it sends back the ETag it got last time)."""
    headers = {"Cache-Control": CACHE_SITE, "ETag": file.etag}
    if status == 200 and browser_has(request, file.etag):
        return Response(status_code=304, headers=headers)
    return Response(file.content, status_code=status, media_type=file.content_type, headers=headers)


def browser_has(request: Request, etag: str) -> bool:
    """Whether the request's If-None-Match header lists this ETag."""
    sent = request.headers.get("If-None-Match", "")
    return sent.strip() == "*" or etag in (tag.strip() for tag in sent.split(","))


def create_router() -> APIRouter:
    """The website's routes. The files are read here, once."""
    router = APIRouter()
    home = load_page("index.html")
    results = load_page("search.html")
    title_template = load_page("manga.html").content
    static_files = load_static_files()
    images = {
        # The tab icon. Ours is an SVG (sharp at every size); browsers accept
        # it at this address as long as it's labelled as SVG.
        "favicon.ico": SiteFile((WEB_FOLDER / "favicon.svg").read_bytes(), "image/svg+xml"),
        # The icon an iPhone uses when the site is added to the home screen
        # (a PNG, which iPhones require).
        "apple-touch-icon.png": SiteFile((WEB_FOLDER / "apple-touch-icon.png").read_bytes(), "image/png"),
        # The picture shown in link previews.
        "og-image.png": SiteFile((WEB_FOLDER / "og-image.png").read_bytes(), "image/png"),
    }

    @router.get("/")
    async def home_page(request: Request) -> Response:
        return send(request, home)

    @router.get("/search")
    async def results_page(request: Request) -> Response:
        # The query (?q=...) is read by search.js in the browser, which then
        # calls /api/search.
        return send(request, results)

    @router.get("/manga/{manga_id}")
    async def title_page(request: Request, manga_id: str) -> Response:
        # The id is read by manga.js in the browser, which then calls
        # /api/manga/{id} (and shows "not found" for unknown ids). The page
        # also tells the browser to start that call straight away.
        return send(request, title_page_for(title_template, manga_id))

    @router.get("/static/{path:path}")
    async def static_file(request: Request, path: str) -> Response:
        # CSS, JavaScript and fonts: /static/css/base.css is the file
        # web/static/css/base.css. Only files read at startup are served, so
        # nothing outside web/static/ can ever be reached, and folders get
        # the "Page not found" page instead of a list of files.
        file = static_files.get(path)
        if file is None:
            return not_found_page()
        return send(request, file)

    @router.get("/{name}")
    async def image(request: Request, name: str) -> Response:
        # Images browsers and apps ask for on their own. Any other single-
        # part address, like /nope, isn't a page of the site.
        file = images.get(name)
        if file is None:
            return not_found_page()
        return Response(file.content, media_type=file.content_type,
                        headers={"Cache-Control": CACHE_IMAGE})

    return router


def title_page_for(template: bytes, manga_id: str) -> SiteFile:
    """The title page for one id, with {{DATA_PRELOAD}} filled in: a link
    that tells the browser to start fetching /api/manga/{id} while it's
    still loading the page's scripts, so the data arrives one trip sooner.

    The id comes from the address, so it's checked with the API's own rule
    (parse_id). Anything else (e.g. /manga/abc) gets no link: manga.js then
    shows "not found" without asking the API at all. So does an id written
    oddly, like /manga/007: manga.js would ask for /api/manga/007, and a
    link to /api/manga/7 wouldn't match it, so the data would be fetched
    twice.
    """
    parsed_id = parse_id(manga_id)
    preload = b""
    if parsed_id is not None and str(parsed_id) == manga_id:
        preload = f'<link rel="preload" href="/api/manga/{parsed_id}" as="fetch" crossorigin>'.encode()
    return SiteFile(template.replace(b"{{DATA_PRELOAD}}", preload), "text/html; charset=utf-8")


def not_found_page() -> Response:
    """The site's styled "Page not found" page (web/404.html), with the 404
    status code, for any address that isn't a page of the site."""
    page = fill_placeholders((WEB_FOLDER / "404.html").read_bytes())
    return Response(page, status_code=404, media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": CACHE_SITE})
