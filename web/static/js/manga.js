// The title page (/manga/{id}): reads the id from the page's address, asks
// our API for that manga, and fills in the cover, title, facts (score,
// status, year, counts, format, genres), AniList link, synopsis and notes. Also handles loading, "not found"
// and errors.
//
// Every piece of text from the API is put on the page with textContent,
// never as raw HTML, so an unusual title or synopsis can never inject code.

import { errorMessage, fillBranding } from "./common.js";
import { readSearch, searchAddress } from "./filters.js";

const article = document.querySelector(".title");
const message = document.querySelector(".title-message");

fillBranding();
setUpBackToResults();

// The address looks like /manga/53390; the id is the last part.
const id = window.location.pathname.split("/").pop();

if (/^\d+$/.test(id)) {
  loadTitle(id);
} else {
  showNotFound(); // not a number, so it can't be a manga
}

// loadTitle asks the API for one manga and shows whatever comes back.
async function loadTitle(id) {
  let response;
  try {
    response = await fetch(`/api/manga/${id}`);
  } catch {
    // The request never got an answer (e.g. the visitor is offline).
    showMessage("Something went wrong. Try again in a moment.");
    return;
  }

  // 404: unknown, or filtered out (adult, not Japanese, a novel).
  // 400: an id the API can't accept (e.g. far too large).
  if (response.status === 404 || response.status === 400) {
    showNotFound();
    return;
  }
  if (!response.ok) {
    showMessage(errorMessage(response.status));
    return;
  }

  renderTitle(await response.json());
}

// --- Showing the title --------------------------------------------------

// renderTitle fills in every part of the page from the API's answer.
// Parts that are missing (no subtitle, no score...) are left empty, and
// the CSS hides empty parts, so nothing ever shows as blank or "—".
function renderTitle(manga) {
  fillBranding(manga.title); // browser tab: "Shingeki no Kyojin · sankomanga"

  renderCover(manga);
  article.querySelector(".title-name").textContent = manga.title;
  article.querySelector(".title-subtitle").textContent = manga.subtitle ?? "";
  renderFacts(article.querySelector(".title-facts"), manga);
  article.querySelector(".title-link").href = manga.url;

  fillParagraphs(article.querySelector(".title-synopsis"), manga.synopsis);
  fillParagraphs(article.querySelector(".title-notes"), manga.notes);

  article.classList.remove("is-loading");
  article.removeAttribute("aria-busy");
}

// renderCover shows the cover in up to three steps, each as soon as it can:
//  1. the cover's own colour (dimmed), straight away;
//  2. the card-size image, which the browser usually already has from the
//     card or home page cover that was clicked, so it appears at once;
//  3. the big, sharp image (often several hundred KB, from AniList's
//     servers), which fades in over the small one when it has downloaded.
function renderCover({ title, coverUrl, coverUrlSmall, coverColor }) {
  const cover = article.querySelector(".title-cover");
  if (coverColor) {
    cover.style.setProperty("--cover-color", coverColor);
  }
  if (coverUrlSmall && coverUrlSmall !== coverUrl) {
    cover.append(coverImage(coverUrlSmall, "")); // alt on the big one only
  }
  if (coverUrl) {
    cover.append(coverImage(coverUrl, `Cover of ${title}`));
  }
}

// coverImage makes one cover image that fades in once it has loaded. The
// CSS stacks a second image on top of the first.
function coverImage(url, alt) {
  const image = document.createElement("img");
  image.alt = alt;
  image.decoding = "async";
  image.addEventListener("load", () => image.classList.add("is-loaded"), { once: true });
  image.src = url;
  return image;
}

// renderFacts fills the facts grid: each fact is a small label ("score")
// over its value ("★ 8.4"). Missing facts are left out entirely (ongoing
// series often have no chapter or volume count), so the grid never shows
// a blank or "—". Genres come last; the CSS stretches them across the grid.
function renderFacts(list, { score, status, year, chapters, volumes, format, genres }) {
  const facts = [
    ["score", score === null ? null : `★ ${score.toFixed(1)}`], // 8 → "8.0"
    ["status", status],
    ["year", year],
    ["chapters", chapters],
    ["volumes", volumes],
    ["format", format],
    ["genres", genres.length > 0 ? genres.join(" · ") : null],
  ];

  for (const [label, value] of facts) {
    if (value === null || value === "") {
      continue;
    }
    // <div class="fact fact--score"><dt>score</dt><dd>★ 8.4</dd></div>
    const fact = document.createElement("div");
    fact.className = `fact fact--${label}`;
    const term = document.createElement("dt");
    term.textContent = label;
    const detail = document.createElement("dd");
    detail.textContent = String(value);
    fact.append(term, detail);
    list.append(fact);
  }
}

// fillParagraphs puts each piece of text in its own paragraph. With none,
// the element stays empty, and the CSS hides it.
function fillParagraphs(element, paragraphs) {
  for (const paragraph of paragraphs) {
    const text = document.createElement("p");
    text.textContent = paragraph;
    element.append(text);
  }
}

// --- Back to the search results -----------------------------------------

// setUpBackToResults makes the search icon lead back to the same search
// results (never a fresh, empty search):
//  - If the visitor came here from our results page, it simply goes
//    "back", which also keeps their scroll position in the results.
//  - Otherwise (e.g. a shared link), it opens the results for the search
//    and filters carried in this page's address (?q=berserk&sort=top,
//    added by the results page).
//  - With no search or filters at all, it goes to the home page.
function setUpBackToResults() {
  const link = document.querySelector(".back-to-results");
  const search = searchAddress(readSearch(window.location.search));

  link.href = search ? `/search${search}` : "/";

  link.addEventListener("click", (event) => {
    if (cameFromResultsPage()) {
      event.preventDefault();
      history.back();
    }
  });
}

// cameFromResultsPage reports whether the previous page was our own
// results page (same site, path /search).
function cameFromResultsPage() {
  if (!document.referrer) {
    return false;
  }
  const previous = new URL(document.referrer);
  return previous.origin === window.location.origin && previous.pathname === "/search";
}

// --- Not found and errors -----------------------------------------------

// showNotFound replaces the title with a short message and a way home.
function showNotFound() {
  showMessage("This title isn't available here. ");

  const home = document.createElement("a");
  home.href = "/";
  home.textContent = "Search for another";
  message.append(home);
}

// showMessage hides the title area and shows one calm line instead.
function showMessage(text) {
  article.hidden = true;
  message.textContent = text;
}
