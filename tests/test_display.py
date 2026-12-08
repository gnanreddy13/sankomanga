"""Tests for display.py.

The descriptions below keep the exact HTML structure AniList sent for each
title, but the story text is shortened to a sentence. The tests only care
about the messy HTML around it.
"""

import pytest

from display import (clean_synopsis, display_format, display_score, display_status,
                     display_subtitle, display_title, split_notes)

SYNOPSIS_CASES = [
    pytest.param(
        "In this post-apocalyptic story, humanity has been devastated by the Titans…"
        "\n<br><br>\n(Source: Kodansha USA)\n<br><br>\n<i>Note: Includes two extra chapters.</i>",
        ["In this post-apocalyptic story, humanity has been devastated by the Titans…",
         "Note: Includes two extra chapters."],
        id="Attack on Titan: Source credit followed by a note",
    ),
    pytest.param(
        "As a child, Monkey D. Luffy was inspired to become a pirate…\n<br><br>\n(Source: VIZ Media)",
        ["As a child, Monkey D. Luffy was inspired to become a pirate…"],
        id="One Piece: newline, double br, newline, then Source at the end",
    ),
    pytest.param(
        "His name is Guts, the Black Swordsman…<br>\n<br>\n(Source: Dark Horse)<br>\n<br>\n"
        "<i>Notes:<br>\n- Volumes 1-5 contain the 16 prequel chapters 0A - 0P.<br>\n"
        "- <a href=\"https://anilist.co/manga/95821/\">Chapter 83</a> was omitted from Volume 13 due to the author’s request.<br>\n"
        "- Volume 14 includes “<a href=\"https://anilist.co/manga/36408/\">Berserk: The Prototype</a>”.</i>",
        ["His name is Guts, the Black Swordsman…",
         "Notes:",
         "- Volumes 1-5 contain the 16 prequel chapters 0A - 0P.",
         "- Chapter 83 was omitted from Volume 13 due to the author’s request.",
         "- Volume 14 includes “Berserk: The Prototype”."],
        id="Berserk: notes list with links",
    ),
    pytest.param(
        "Fujino is a fourth grader who draws a manga strip for the school newspaper…"
        "\n<br><br>\n(Source: MANGA Plus)<br><br>\n"
        "<i>Note: The one-shot was compiled in a special volume, released on September 3, 2021.<i>",
        ["Fujino is a fourth grader who draws a manga strip for the school newspaper…",
         "Note: The one-shot was compiled in a special volume, released on September 3, 2021."],
        id="Look Back: note ends with an unclosed <i> instead of </i>",
    ),
    pytest.param(
        "What do you do when your favorite game shuts down?…<br><br>(Source: Yen Press)",
        ["What do you do when your favorite game shuts down?…"],
        id="Overlord: no newlines at all",
    ),
    pytest.param(
        "A collection of one-shots:<br><br>\n1. Oyome ni Oideyo!<br>\n"
        "After his sister runs away from her arranged marriage…<br><br>\n"
        "2. Mr. Valentine!<br><br>\n3. Love&hearts;Bubble&hearts;Bathtime\n",
        ["A collection of one-shots:",
         "1. Oyome ni Oideyo!",
         "After his sister runs away from her arranged marriage…",
         "2. Mr. Valentine!",
         "3. Love♥Bubble♥Bathtime"],
        id="Oyome ni Oideyo: numbered list and HTML entities",
    ),
    pytest.param(
        "Meet Punpun Punyama.<br>\nHe wants to win a Nobel Prize and save the world.<br>\n"
        "That’s what he wants, but what does he get…?\n<br><br>\n(Source: VIZ Media)",
        ["Meet Punpun Punyama.",
         "He wants to win a Nobel Prize and save the world.",
         "That’s what he wants, but what does he get…?"],
        id="Oyasumi Punpun: single br as line breaks",
    ),
    pytest.param(
        "Akira has just run away from home…\n",
        ["Akira has just run away from home…"],
        id="Karappo na Bokutachi: no Source credit, trailing newline",
    ),
    pytest.param(
        "First paragraph.<br><br>\r\nSecond\r\nparagraph.",
        ["First paragraph.", "Second paragraph."],
        id="Windows line endings and a line break inside a paragraph",
    ),
    pytest.param(
        "One.<BR />Two.<br/>(source: Someone)",
        ["One.", "Two."],
        id="br variants and a lowercase source credit",
    ),
    pytest.param(
        "I &lt;3 manga &amp; you",
        ["I <3 manga & you"],
        id="escaped angle bracket survives (tags removed before decoding)",
    ),
    pytest.param(
        "Based on a story (Source: the author's blog) from 2010.",
        ["Based on a story (Source: the author's blog) from 2010."],
        id="Source mention that isn't the whole paragraph is kept",
    ),
    pytest.param("", [], id="empty description"),
    pytest.param(None, [], id="null description"),
]


@pytest.mark.parametrize("description, want", SYNOPSIS_CASES)
def test_clean_synopsis(description, want):
    assert clean_synopsis(description) == want


@pytest.mark.parametrize("paragraphs, want_story, want_notes", [
    pytest.param(
        ["In this post-apocalyptic story, humanity has been devastated by the Titans…",
         "Note: Includes two extra chapters."],
        ["In this post-apocalyptic story, humanity has been devastated by the Titans…"],
        ["Includes two extra chapters."],
        id="Attack on Titan: one note, label removed",
    ),
    pytest.param(
        ["His name is Guts, the Black Swordsman…",
         "Notes:",
         "- Volumes 1-5 contain the 16 prequel chapters 0A - 0P.",
         "- Chapter 83 was omitted from Volume 13 due to the author’s request.",
         "- Volume 14 includes “Berserk: The Prototype”."],
        ["His name is Guts, the Black Swordsman…"],
        ["Volumes 1-5 contain the 16 prequel chapters 0A - 0P.",
         "Chapter 83 was omitted from Volume 13 due to the author’s request.",
         "Volume 14 includes “Berserk: The Prototype”."],
        id="Berserk: a bare Notes: label is dropped, and so are the dashes",
    ),
    pytest.param(
        ["Meet Punpun Punyama.", "He wants to win a Nobel Prize and save the world."],
        ["Meet Punpun Punyama.", "He wants to win a Nobel Prize and save the world."],
        [],
        id="Oyasumi Punpun: no notes",
    ),
    pytest.param(
        ["A collection of one-shots:", "1. Oyome ni Oideyo!", "- a dash in the story stays"],
        ["A collection of one-shots:", "1. Oyome ni Oideyo!", "- a dash in the story stays"],
        [],
        id="dashes before any note are part of the story",
    ),
    pytest.param(
        ["Story.", "NOTES :  First.", "Second."],
        ["Story."],
        ["First.", "Second."],
        id="label in capitals with spaces; everything after it is notes",
    ),
    pytest.param(
        ["A note about the author's note: unusual.", "Story continues."],
        ["A note about the author's note: unusual.", "Story continues."],
        [],
        id="note in the middle of a sentence is not a label",
    ),
    pytest.param(["Note: Only a note."], [], ["Only a note."], id="nothing but a note"),
    pytest.param([], [], [], id="empty"),
])
def test_split_notes(paragraphs, want_story, want_notes):
    assert split_notes(paragraphs) == (want_story, want_notes)


TITLE_CASES = [
    pytest.param({"romaji": "Shingeki no Kyojin", "english": "Attack on Titan", "native": "進撃の巨人"},
                 "Shingeki no Kyojin", "Attack on Titan",
                 id="Attack on Titan: English differs, so it's the subtitle"),
    pytest.param({"romaji": "ONE PIECE", "english": "One Piece", "native": "ONE PIECE"},
                 "ONE PIECE", None,
                 id="ONE PIECE: English and native only differ by case, so no subtitle"),
    pytest.param({"romaji": "Oyome ni Oideyo!", "english": None, "native": "お嫁においでよ！"},
                 "Oyome ni Oideyo!", "お嫁においでよ！",
                 id="Oyome ni Oideyo: no English title, so native is the subtitle"),
    pytest.param({"romaji": "Karappo na Bokutachi"},
                 "Karappo na Bokutachi", None,
                 id="Karappo na Bokutachi: romaji only"),
    pytest.param({"romaji": "Shingeki no Kyojin Volume 0", "english": "Attack on Titan Volume 0\r\n"},
                 "Shingeki no Kyojin Volume 0", "Attack on Titan Volume 0",
                 id="stray whitespace is trimmed (real AniList data)"),
    pytest.param({"romaji": "  ", "english": "Look Back", "native": "ルックバック"},
                 "Look Back", "ルックバック",
                 id="romaji missing: English becomes the title, native the subtitle"),
    pytest.param({}, "Untitled", None, id="no titles at all"),
]


@pytest.mark.parametrize("title, want_title, want_subtitle", TITLE_CASES)
def test_display_title_and_subtitle(title, want_title, want_subtitle):
    got_title = display_title(title)
    assert got_title == want_title
    assert display_subtitle(title, got_title) == want_subtitle


@pytest.mark.parametrize("score, want", [(84, 8.4), (80, 8.0), (100, 10.0), (0, 0.0), (None, None)])
def test_display_score(score, want):
    assert display_score(score) == want


@pytest.mark.parametrize("status, want", [
    ("FINISHED", "Finished"),
    ("RELEASING", "Ongoing"),
    ("NOT_YET_RELEASED", "Not yet released"),
    ("CANCELLED", "Cancelled"),
    ("HIATUS", "On hiatus"),
    ("SOMETHING_NEW", None),
    (None, None),
])
def test_display_status(status, want):
    assert display_status(status) == want


@pytest.mark.parametrize("format_code, want", [
    ("MANGA", "Manga"),
    ("ONE_SHOT", "One Shot"),
    ("NOVEL", "NOVEL"),  # never requested, but passed through rather than hidden
])
def test_display_format(format_code, want):
    assert display_format(format_code) == want
