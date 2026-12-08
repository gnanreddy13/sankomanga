"""Starts sankomanga: one program that serves both the website and its API.

Run it with `python main.py`, then open http://localhost:8080.
"""

import asyncio
import contextlib
import logging

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from starlette.exceptions import HTTPException

import api
import config
import pages
from anilist import AniListClient
from cache import CachingSource
from logs import log, log_requests, set_up_logging
from ratelimit import IPLimiter

# How long we let in-flight requests finish after being asked to stop. A
# request can be waiting on AniList for up to ANILIST_TIMEOUT (10s), so we
# allow that plus a few seconds of margin.
SHUTDOWN_SECONDS = 15


def create_app(source=None) -> FastAPI:
    """Builds the whole app.

    source is where manga data comes from. Normally that's AniList behind
    our cache; tests pass a fake instead, so they never call AniList.
    """
    real_anilist = None
    if source is None:
        # The handlers get their manga data through the cache, which asks
        # the real AniList client only when it doesn't already have the
        # answer.
        real_anilist = AniListClient()
        source = CachingSource(real_anilist)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        # Runs once when the server starts (before `yield`) and once when it
        # stops (after). Keep the home page's covers ready in the
        # background, so no visitor waits for AniList.
        warming = None
        if isinstance(source, CachingSource):
            warming = asyncio.create_task(source.keep_showcase_warm())
        yield
        if warming:
            warming.cancel()
        if real_anilist:
            await real_anilist.close()

    # The automatic API documentation pages FastAPI can add are turned off:
    # the site's addresses are only the ones in api.py and pages.py.
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  redirect_slashes=False)
    app.state.source = source
    app.state.ip_limiter = IPLimiter()

    app.include_router(api.router)
    app.include_router(pages.create_router())

    # Middleware runs around every request. The last one added runs first:
    # log_requests (logs.py) logs each request and adds the Server-Timing
    # header, around GZipMiddleware, which compresses responses (roughly
    # 3-5x smaller to send) for browsers that accept it. Responses under
    # 500 bytes aren't worth compressing and are sent as they are.
    app.add_middleware(GZipMiddleware, minimum_size=500)
    app.middleware("http")(log_requests)

    @app.exception_handler(api.TooManyRequests)
    async def too_many_requests(request: Request, err: api.TooManyRequests):
        return api.too_many_requests_response(err)

    @app.exception_handler(HTTPException)
    async def no_such_address(request: Request, err: HTTPException):
        # FastAPI raises this for an address no route matches (404), or a
        # method a route doesn't accept, like POST (405).
        if not request.url.path.startswith("/api/"):
            # Not a page of the site: the styled "Page not found" page.
            return pages.not_found_page()
        if err.status_code == 405:
            # The Allow header tells the client which methods would work.
            return api.error_response(405, "method not allowed", {"Allow": "GET, HEAD"})
        # Even mistakes come back in our standard JSON error shape.
        return api.error_response(404, "not found")

    return app


def main() -> None:
    set_up_logging()
    log(logging.INFO, "listening", app=config.APP_NAME, url=f"http://localhost:{config.port()}")
    uvicorn.run(
        create_app(),
        host="0.0.0.0",
        port=config.port(),
        # Use our logging setup, and don't log each request twice: our own
        # middleware already does.
        log_config=None,
        access_log=False,
        # Don't trust addresses in X-Forwarded-For: who a visitor is, is
        # decided in ratelimit.py, using TRUSTED_PROXY_HEADER.
        proxy_headers=False,
        # When asked to stop (Ctrl-C, or the host deploying a new version),
        # stop accepting requests and let in-flight ones finish first.
        timeout_graceful_shutdown=SHUTDOWN_SECONDS,
        # How long an idle connection may stay open for its next request.
        timeout_keep_alive=60,
    )


if __name__ == "__main__":
    main()
