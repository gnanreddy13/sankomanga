"""The JSON API: /api/health, /api/search, /api/manga/{id}, /api/showcase.

These are the public handlers: every visitor gets the same answer, so their
responses are safe to cache and share. Any future user-specific handlers
(accounts, settings) belong in a separate file and must never use the
shared cache.

Errors always have the same shape: {"error": "..."}.
"""

import json
import logging
import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

import api_responses
from anilist import (GENRES, SORTS, STATUSES, NotFound, RateLimited, SearchFilters, UpstreamBad,
                     UpstreamUnavailable)
from logs import log
from ratelimit import client_key, retry_after_seconds

# The longest search query we accept, in characters.
MAX_QUERY_LENGTH = 100

# The last search page we serve. It stops anyone from crawling AniList's
# catalog through us; real users never page this far.
MAX_PAGE = 50

# AniList's ids are 32-bit numbers, so nothing bigger can exist. Without
# this limit, a huge id would reach AniList and come back as a confusing
# "upstream error" instead of a simple "invalid id".
MAX_ID = 2**31 - 1

# Cache-Control header values. This header tells browsers (and any proxy in
# between) whether, and for how long, they may reuse a response without
# asking us again.

# Any cache may keep the answer for 5 minutes. Only for responses that are
# the same for every visitor. Future user-specific responses must use
# "private" or "no-store" instead.
CACHE_PUBLIC = "public, max-age=300"

# The home page covers change only every few hours, so browsers may keep
# them for an hour.
CACHE_SHOWCASE = "public, max-age=3600"

# Never keep the answer. Used for errors (a "try again shortly" must not be
# replayed for 5 minutes) and for the health check (which must always
# reflect the server right now).
CACHE_NO_STORE = "no-store"


def json_response(status: int, body, cache_control: str, headers: dict | None = None) -> Response:
    """A JSON response with the given status and Cache-Control header."""
    return Response(
        content=json.dumps(body, ensure_ascii=False, separators=(",", ":")),
        status_code=status,
        media_type="application/json; charset=utf-8",
        headers={"Cache-Control": cache_control, **(headers or {})},
    )


def error_response(status: int, message: str, headers: dict | None = None) -> Response:
    """An error in the standard {"error": "..."} shape. Errors are never
    cached by browsers or proxies."""
    return json_response(status, {"error": message}, CACHE_NO_STORE, headers)


class TooManyRequests(Exception):
    """A visitor went over the per-visitor limit. main.py turns it into a
    429 response."""

    def __init__(self, retry_after: float):
        self.retry_after = retry_after


def limit_per_ip(request: Request) -> None:
    """Lets each visitor call the data endpoints only at the per-visitor rate.

    FastAPI runs this before the handlers that list it in `dependencies`.
    One limiter is shared by all of them, so a visitor's allowance covers
    them together. Health checks aren't limited.
    """
    limiter = request.app.state.ip_limiter
    ok, wait = limiter.allow(client_key(request, limiter.proxy_header))
    if not ok:
        raise TooManyRequests(wait)


def too_many_requests_response(err: TooManyRequests) -> Response:
    return error_response(429, "too many requests, try again shortly",
                          {"Retry-After": str(retry_after_seconds(err.retry_after))})


router = APIRouter(prefix="/api")
limited = [Depends(limit_per_ip)]


@router.get("/health")
async def health() -> Response:
    """Reports that the server is running.

    It deliberately does not call AniList: a health check should say
    whether *our* server is up, and it shouldn't spend AniList's rate limit
    every time a monitor pings it.
    """
    return json_response(200, {"status": "ok"}, CACHE_NO_STORE)


@router.get("/search", dependencies=limited)
async def search(request: Request, q: str = "", page: str = "", status: str = "", sort: str = "") -> Response:
    """GET /api/search?q=...&genre=...&status=...&sort=...&page=...

    Everything is optional, but there must be a query or at least one
    filter: with no query, it's browsing (e.g. top rated romance).
    """
    # Everything is read as plain text and checked here, rather than by
    # FastAPI, so mistakes get our own {"error": ...} messages. genre can
    # appear more than once (?genre=Romance&genre=Sports), so it's read
    # as a list straight from the address.
    query = q.strip()
    genres = request.query_params.getlist("genre")

    if not (query or genres or status or sort):
        return error_response(400, "query must not be empty, or choose a filter")
    # len counts characters, not bytes, so a 40-character Japanese query
    # isn't rejected as "too long".
    if len(query) > MAX_QUERY_LENGTH:
        return error_response(400, f"query must be at most {MAX_QUERY_LENGTH} characters")

    page_number = parse_page(page)
    if page_number is None:
        return error_response(400, f"page must be a whole number from 1 to {MAX_PAGE}")

    filters, problem = parse_filters(query, genres, status, sort)
    if problem:
        return error_response(400, problem)

    try:
        result = await request.app.state.source.search_manga(query, page_number, filters)
    except Exception as err:
        return upstream_error_response(err)
    return json_response(200, api_responses.to_search_response(query, page_number, filters, result), CACHE_PUBLIC)


@router.get("/manga/{manga_id}", dependencies=limited)
async def manga_detail(request: Request, manga_id: str) -> Response:
    """GET /api/manga/{id}"""
    parsed_id = parse_id(manga_id)
    if parsed_id is None:
        return error_response(400, "invalid id")

    try:
        media = await request.app.state.source.get_manga(parsed_id)
    except Exception as err:
        return upstream_error_response(err)

    detail = api_responses.to_detail(media)

    # If AniList ever adds a status we don't know, we show null. Log it so
    # we notice and can add the new status to STATUS_TEXT in display.py.
    if media.get("status") and detail["status"] is None:
        log(logging.WARNING, "unknown AniList status", status=media["status"], id=media["id"])

    return json_response(200, detail, CACHE_PUBLIC)


@router.get("/showcase", dependencies=limited)
async def showcase(request: Request) -> Response:
    """GET /api/showcase: covers of popular titles for the decorative
    animation on the home page."""
    try:
        popular = await request.app.state.source.popular_manga()
    except Exception as err:
        return upstream_error_response(err)
    return json_response(200, api_responses.to_showcase_response(popular), CACHE_SHOWCASE)


def parse_page(raw: str) -> int | None:
    """The optional page parameter. Missing means page 1; None means it isn't
    a whole number from 1 to MAX_PAGE."""
    if raw == "":
        return 1
    if not re.fullmatch(r"[0-9]+", raw) or not 1 <= int(raw) <= MAX_PAGE:
        return None
    return int(raw)


def parse_filters(query: str, genres: list[str], status: str, sort: str) -> tuple[SearchFilters | None, str]:
    """Checks the filters from the address and returns them, or an error
    message saying what's wrong (the other half is then None or "").

    Genres are matched exactly as AniList spells them ("Slice of Life").
    Picking one twice counts once, and they're kept in alphabetical order,
    so the same choice always looks the same to the cache.
    """
    for genre in genres:
        if genre not in GENRES:
            return None, f"unknown genre: {genre}"
    if status and status not in STATUSES:
        return None, f"status must be one of: {', '.join(STATUSES)}"
    if sort and sort not in SORTS:
        return None, f"sort must be one of: {', '.join(SORTS)}"
    if sort == "match" and not query:
        return None, "sort match needs a query"

    # Without a choice: the best match for a search, the most popular when
    # browsing.
    if not sort:
        sort = "match" if query else "popular"
    return SearchFilters(genres=tuple(sorted(set(genres))), status=status, sort=sort), ""


def parse_id(raw: str) -> int | None:
    """A manga id from the URL, or None unless it's a whole number from 1 to
    MAX_ID."""
    if not re.fullmatch(r"[0-9]+", raw) or not 1 <= int(raw) <= MAX_ID:
        return None
    return int(raw)


def upstream_error_response(err: Exception) -> Response:
    """Turns an error from the manga source into the right response.

    For server-side problems (5xx), the details are logged for us, and the
    visitor only sees a short, generic message.
    """
    unavailable = "upstream service unavailable, try again shortly"

    # RateLimited comes before UpstreamUnavailable because it's a kind of
    # UpstreamUnavailable: the first matching branch wins.
    if isinstance(err, NotFound):
        return error_response(404, "manga not found")
    if isinstance(err, RateLimited):
        log(logging.WARNING, "AniList rate limit", err=str(err))
        # Pass AniList's requested wait on to the visitor, if it gave one.
        headers = {"Retry-After": str(err.retry_after_seconds)} if err.retry_after_seconds > 0 else None
        return error_response(503, unavailable, headers)
    if isinstance(err, UpstreamUnavailable):
        log(logging.ERROR, "AniList unavailable", err=str(err))
        return error_response(503, unavailable)
    if isinstance(err, UpstreamBad):
        log(logging.ERROR, "AniList sent a bad response", err=str(err))
        return error_response(502, "upstream service error")
    log(logging.ERROR, "unexpected error", err=repr(err))
    return error_response(500, "internal error")
