"""Logging, and the middleware that logs every request.

A middleware wraps every request: it runs some code before and after the
handler, without the handlers knowing about it. Ours logs one line per
request and adds a Server-Timing header, so you can see backend time in the
browser's DevTools.

Every log line is key=value pairs, e.g.
`level=INFO msg=request method=GET path=/api/manga/1 status=200 dur_ms=3.1 cache=hit`,
which is easy to read and easy to search or filter.
"""

import logging
import sys
import time
from contextvars import ContextVar

from fastapi import Request

# Values for the cache part of logs and the Server-Timing header.
CACHE_HIT = "hit"
CACHE_MISS = "miss"

logger = logging.getLogger("sankomanga")
logger.setLevel(logging.INFO)  # log every request, not only warnings


def set_up_logging() -> None:
    """Sends all logging to standard output as key=value lines."""
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="time=%(asctime)s level=%(levelname)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )


def log(level: int, message: str, **fields) -> None:
    """Logs one line: msg="..." followed by each field as key=value."""
    parts = [f"msg={quote(message)}"]
    parts += [f"{key}={quote(value)}" for key, value in fields.items()]
    logger.log(level, " ".join(parts))


def quote(value) -> str:
    """Puts a value in quotes if it has spaces or quotes, so lines stay easy
    to split into key=value pairs."""
    text = str(value)
    if text == "" or any(char in text for char in ' "='):
        return '"' + text.replace('"', '\\"') + '"'
    return text


# Facts about the request being handled right now, collected so the
# middleware can report them at the end. The cache fills in "cache" through
# mark_cache_result.
#
# A ContextVar is a variable with a separate value for each request, even
# though all requests run on the same thread. The middleware puts a fresh
# dict in it for every request.
current_request: ContextVar[dict | None] = ContextVar("current_request", default=None)


def mark_cache_result(result: str) -> None:
    """Records whether this request was answered from the cache.

    Safe to call outside a request (e.g. in tests or the background showcase
    refresh): then there's nowhere to record it, and it does nothing.
    """
    info = current_request.get()
    if info is not None:
        info["cache"] = result


async def log_requests(request: Request, call_next):
    """Logs every request and adds the Server-Timing header.

    The header shows how long our backend took, and whether the cache was
    hit, e.g. `app;dur=3.1, cache;desc="hit"`.

    Visitor IP addresses are deliberately not logged: we don't need them to
    debug, and leaving them out keeps personal data out of our logs.
    """
    start = time.perf_counter()
    info = {"cache": ""}
    current_request.set(info)

    response = await call_next(request)

    duration = time.perf_counter() - start
    response.headers["Server-Timing"] = server_timing(duration, info["cache"])
    log_request(request, response.status_code, duration, info["cache"])
    return response


def log_request(request: Request, status: int, duration: float, cache_result: str) -> None:
    """Writes the one log line for a finished request. Server errors are
    logged at ERROR level so they stand out; everything else is INFO."""
    path = request.url.path
    if request.url.query:
        path += "?" + request.url.query  # e.g. /api/search?q=berserk

    fields = {"method": request.method, "path": path, "status": status,
              "dur_ms": f"{milliseconds(duration):.1f}"}
    if cache_result:
        fields["cache"] = cache_result

    log(logging.ERROR if status >= 500 else logging.INFO, "request", **fields)


def server_timing(duration: float, cache_result: str) -> str:
    """The Server-Timing header value.

    The format is defined by a web standard, so browsers' DevTools can
    display it: "app;dur=3.1" means a step named "app" took 3.1 milliseconds.
    """
    value = f"app;dur={milliseconds(duration):.1f}"
    if cache_result:
        value += f', cache;desc="{cache_result}"'
    return value


def milliseconds(seconds: float) -> float:
    """Seconds as milliseconds, rounded to one decimal."""
    return round(seconds * 1000, 1)
