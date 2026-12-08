"""Turns AniList's raw values into what our API shows.

Titles, subtitles, cleaned-up synopses, scores, statuses and formats.
Every function here only looks at its inputs and returns a result, with no
network or HTTP involved. That makes the display rules easy to test and
easy to change in one place.
"""

import html
import re

# Regular expressions are compiled once, when the program starts, and
# reused for every request. re.IGNORECASE means "ignore upper/lower case".

# Line-break tags: <br>, <br/>, <br />, <BR>, ...
BR_TAG = re.compile(r"<br\s*/?>", re.IGNORECASE)

# Any other HTML tag, opening or closing, e.g. <i>, </i>, <a href="...">.
# We remove the tag but keep the text around it.
ANY_TAG = re.compile(r"<[^>]*>")

# One or more spaces, tabs, or line breaks.
WHITESPACE_RUN = re.compile(r"\s+")

# A paragraph that is only a credit like "(Source: VIZ Media)". We drop
# these: the site credits AniList on every page instead (see "Synopsis" in
# docs/api-contract.md).
SOURCE_CREDIT = re.compile(r"^\(source:.*\)$", re.IGNORECASE)

# The label that starts AniList's notes after the story: "Note: ..." or a
# paragraph that's just "Notes:" with a list after it. Upper/lower case and
# the spaces around the colon don't matter.
NOTE_LABEL = re.compile(r"^notes?\s*:\s*", re.IGNORECASE)

# The dash or bullet in front of each line of a notes list ("- Volume 14...").
LIST_MARK = re.compile(r"^[-•*]\s*")

# Shown in the (so far never seen) case that AniList has no title at all,
# because our API promises the title is never null.
UNTITLED = "Untitled"


def trimmed(text: str | None) -> str:
    """The text without surrounding whitespace, or "" if it's None.

    AniList sometimes sends stray whitespace, e.g.
    "Attack on Titan Volume 0\\r\\n".
    """
    return text.strip() if text else ""


def display_title(title: dict) -> str:
    """The main title: romaji first, then English, then native."""
    for candidate in (title.get("romaji"), title.get("english"), title.get("native")):
        if text := trimmed(candidate):
            return text
    return UNTITLED


def display_subtitle(title: dict, main_title: str) -> str | None:
    """The line shown under the title.

    The English title if it differs from the main title, otherwise the
    native title if that differs, otherwise None (no subtitle).

    "Differs" ignores upper/lower case, so "ONE PIECE" with English title
    "One Piece" doesn't get a subtitle that just repeats it.
    """
    for candidate in (title.get("english"), title.get("native")):
        text = trimmed(candidate)
        if text and text.casefold() != main_title.casefold():
            return text
    return None


def clean_synopsis(description: str | None) -> list[str]:
    """Turns AniList's HTML description into a list of plain-text paragraphs."""
    paragraphs = []
    if not description:
        return paragraphs

    # Every <br> starts a new paragraph.
    for piece in BR_TAG.split(description):
        # Remove the remaining tags first, and only then decode entities like
        # &hearts; or &lt;. In the other order, text that is meant to show "<"
        # (written as &lt;) would become "<" and then be mistaken for the
        # start of a tag and deleted.
        text = ANY_TAG.sub("", piece)
        text = html.unescape(text)

        # Collapse line breaks and repeated spaces into one space. AniList
        # shows descriptions as HTML, where a bare line break is just a space.
        text = WHITESPACE_RUN.sub(" ", text).strip()

        if not text or SOURCE_CREDIT.match(text):
            continue
        paragraphs.append(text)
    return paragraphs


def split_notes(paragraphs: list[str]) -> tuple[list[str], list[str]]:
    """Splits cleaned synopsis paragraphs into the story and the notes.

    The notes start at the first paragraph that begins with "Note:" or
    "Notes:", and everything after it is notes too. That label, and the dash
    in front of each line of a list, are removed: the title page shows notes
    in their own quieter style, which already says what they are.

    A note AniList didn't label stays in the story: rare, and harmless.
    """
    for index, paragraph in enumerate(paragraphs):
        if NOTE_LABEL.match(paragraph):
            story, notes = paragraphs[:index], paragraphs[index:]
            break
    else:
        return paragraphs, []  # no notes

    cleaned = []
    for note in notes:
        note = LIST_MARK.sub("", NOTE_LABEL.sub("", note, count=1))
        if note:  # a bare "Notes:" is left empty: drop it
            cleaned.append(note)
    return story, cleaned


def display_score(score: int | None) -> float | None:
    """AniList's 0-100 score as our 0-10 score: 84 -> 8.4."""
    if score is None:
        return None
    return score / 10


# AniList's status codes and the text we show for them.
STATUS_TEXT = {
    "FINISHED": "Finished",
    "RELEASING": "Ongoing",  # clearer than AniList's "Releasing"
    "NOT_YET_RELEASED": "Not yet released",
    "CANCELLED": "Cancelled",
    "HIATUS": "On hiatus",
}


def display_status(status: str | None) -> str | None:
    """The text for a status, or None if it's missing or one we don't know
    (e.g. if AniList adds a new one)."""
    return STATUS_TEXT.get(status)


def display_format(format_code: str | None) -> str:
    """The text for a format.

    Our AniList queries only ask for MANGA and ONE_SHOT, so anything else is
    passed through unchanged rather than hidden.
    """
    match format_code:
        case "MANGA":
            return "Manga"
        case "ONE_SHOT":
            return "One Shot"
        case _:
            return format_code or ""
