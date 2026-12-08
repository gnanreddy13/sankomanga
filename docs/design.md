# Design

How sankomanga looks and why. The full log of decisions, including
everything tried and dropped, is in [design-history.md](design-history.md).

## Principles

- **Minimal and quiet.** Pure black, white text, one faint grey. The covers
  bring the colour.
- **Only what's useful.** Each screen shows just what you need, and missing
  facts are left out rather than shown as "—".
- **For everyone.** Works with the keyboard, screen readers and touch, and
  every animation stops with "reduce motion".

## Throughout

- **Colours:** black `#000` background. The faintest grey, `#77777f`, still
  passes contrast for small text.
- **Font:** Inter everywhere; Noto Sans JP for サンコー.
- **Wordmark:** **SANKO** in solid white, **MANGA** as a white outline. Big on
  the home page, small (linking home) at the top of the other pages, where
  MANGA glows on hover.
- **Glow:** covers have a soft white glow, the same on every page.
- **Page changes:** a 0.25s crossfade between pages.
- **Credit:** "Data from [AniList logo]" on every page.
- **Icons:** サ on black for the browser tab and the iPhone home screen. Link
  previews show the wordmark on black.

## Home

- **Middle:** the wordmark and the tagline "explore your next manga". On
  phones the name stacks, SANKO over MANGA.
- **SANKO ↔ サンコー:** every 6 seconds SANKO turns into its Japanese spelling,
  sound by sound (SA→サ, N→ン, KO→コー), for 3 seconds. サンコー (sankō)
  sounds like 参考, "reference".
- **Covers:** 8 popular manga float around the name (4 on phones), bobbing
  slowly and shifting a little with the mouse. Every 5 seconds one dissolves
  into another. Each is a link to its title page; on desktops, pointing at
  one lifts it and shows its title.
- **Corners:** "Type to search" (or "Tap to search") bottom-left, the AniList
  credit bottom-right.
- **Search:** no search bar. Typing, "/", or clicking anywhere opens a search
  box over the blurred page; Esc, clicking outside or "back" closes it.

## Results

- **Header:** the small wordmark, the search line with the current search,
  the filters, and the count ("6 results", or "20 closest matches" when there
  are more).
- **Filters:** one quiet line of text under the search line, `Any genre ⌄ ·
  Any status ⌄ · Popular ⌄`, dim like the cards' info line; anything chosen
  turns white. Each opens the same small dark menu (the same on phones; the
  arrow, drawn in CSS, points up while open). Status and sort: pick one, with
  a tick on the current one. Genre: checkboxes in two columns, applied when
  the menu closes. With filters, the title is
  optional: no title is browsing ("20 top rated manga"). Ecchi isn't offered
  as a genre, like on the home page covers.
- **Grid:** 5 covers a row on laptops, 3 on phones. Each card: cover, title,
  and one dim line like `2009 · Manga · Ongoing · ★ 8.4`.
- **Hover:** the cover lifts slightly and glows.
- **Empty or failing:** one calm line, e.g. "No manga found for "xyz"", or
  "No manga match these filters. Try removing one."

## Title page

- **Top:** the small wordmark on the left, "back to [search]" on the right
  (back to the same results).
- **Layout:** the cover on the left, the details on the right (stacked on
  phones).
- **Details:** title and subtitle, then the facts as a grid of small grey
  labels over white values, three to a row: score, status, year, chapters,
  volumes, format (missing ones are left out). Genres are the last row, as
  text across the full width (`Action · Drama · Fantasy`). Under them, "View
  on AniList ↗" as an outlined button with AniList's official logo (loaded
  from their server), so it's in view without scrolling. Then the synopsis.
- **Notes:** AniList's notes after the story (e.g. "Volume 14 includes…") are
  kept but quieter: under a short line, smaller and in the faint grey, without
  the "Notes:" label or dashes. With no notes, nothing shows.

## 404

A small centred "Page not found" with the small wordmark to go home.

## How it's built

Plain HTML, CSS and JavaScript, no framework and no build step. Each page has
its own HTML file, script and stylesheet (`home.css`, `results.css`,
`title.css`), on top of a shared `base.css`. The Python server reads them
when it starts and serves them.

**Loading:** each page tells the browser up front about the scripts it
imports (and the home and title pages about their data), so everything is
fetched at once instead of one step after another. The title page shows the
card-size cover first (usually already downloaded) and fades the sharp one
in over it. Placeholders shimmer only for what's still on its way.
