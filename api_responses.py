"""Builds the JSON our API sends (see docs/api-contract.md) from AniList's
raw data.

Every key is always present, as the contract promises: a missing value is
None (null in the JSON) and a missing list is [].
"""

from anilist import SearchFilters, SearchPage
from display import (clean_synopsis, display_format, display_score, display_status,
                     display_subtitle, display_title, split_notes)


def to_search_response(query: str, page: int, filters: SearchFilters, result: SearchPage) -> dict:
    """The body of GET /api/search. It repeats the filters that were used,
    including the sort chosen when none was asked for, so the page can show
    them."""
    return {
        "query": query,
        "genres": list(filters.genres),
        "status": filters.status or None,
        "sort": filters.sort,
        "page": page,
        "hasNextPage": result.has_next_page,
        "results": [to_card(media) for media in result.media],
    }


def to_card(media: dict) -> dict:
    """One search result card. Cards use the smaller cover image
    (coverImage.large) because they're shown small, in a grid."""
    cover = media.get("coverImage") or {}
    return {
        "id": media["id"],
        "title": display_title(media.get("title") or {}),
        "coverUrl": cover.get("large"),
        "coverColor": cover.get("color"),
        "year": (media.get("startDate") or {}).get("year"),
        "format": display_format(media.get("format")),
        "status": display_status(media.get("status")),  # lets the card mark ongoing titles
        "score": display_score(media.get("averageScore")),
    }


def to_detail(media: dict) -> dict:
    """The body of GET /api/manga/{id}. It uses the biggest cover image
    (coverImage.extraLarge) because the title page shows it large.

    It also sends the card-size cover (coverImage.large, often several times
    smaller). The visitor's browser usually has it already, from the card or
    home page cover they clicked, so the title page can show it instantly
    while the big one downloads."""
    titles = media.get("title") or {}
    title = display_title(titles)
    cover = media.get("coverImage") or {}
    synopsis, notes = split_notes(clean_synopsis(media.get("description")))
    return {
        "id": media["id"],
        "title": title,
        "subtitle": display_subtitle(titles, title),
        "format": display_format(media.get("format")),
        "status": display_status(media.get("status")),
        "year": (media.get("startDate") or {}).get("year"),
        "chapters": media.get("chapters"),
        "volumes": media.get("volumes"),
        "score": display_score(media.get("averageScore")),
        "genres": media.get("genres") or [],
        "synopsis": synopsis,
        "notes": notes,  # e.g. which volumes hold which chapters
        "coverUrl": cover.get("extraLarge"),
        "coverUrlSmall": cover.get("large"),
        "coverColor": cover.get("color"),
        "url": media.get("siteUrl") or "",
    }


def to_showcase_response(popular: list[dict]) -> dict:
    """The body of GET /api/showcase: covers for the home page.

    It sends two sizes of each cover, so the browser can pick the one that
    fits the screen: coverImage.large (230px wide; plenty for ordinary
    screens) and coverImage.extraLarge (460px wide; for sharp "Retina"
    screens, which draw two or more pixels per CSS pixel). If AniList has no
    extra-large image, the normal one is used for both. Titles without a
    cover image are skipped: a cover is the only thing the showcase shows.

    id and title aren't shown today, but they cost nothing and keep the door
    open for making covers clickable later.
    """
    covers = []
    for media in popular:
        cover = media.get("coverImage") or {}
        if not cover.get("large"):
            continue
        covers.append({
            "id": media["id"],
            "title": display_title(media.get("title") or {}),
            "coverUrl": cover["large"],
            "coverUrl2x": cover.get("extraLarge") or cover["large"],
            "coverColor": cover.get("color"),
        })
    return {"covers": covers}
