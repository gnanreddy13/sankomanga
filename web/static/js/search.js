// The results page (/search?q=...): reads the search term and filters from
// the page's address, asks our API for matching manga, and shows them as a
// grid of cards. With filters but no search term, it's browsing (e.g. top
// rated romance). Also handles the in-between moments: loading, no
// results, more than one page of results, and errors.
//
// Every piece of text from the API or the address bar is put on the page
// with textContent, never as raw HTML, so an unusual title or search term
// can never inject code. (The only raw HTML is the fixed, data-free markup
// of the loading placeholders.)

import { addClearButton, errorMessage, fillBranding, focusSearchOnSlash, preventEmptySearch } from "./common.js";
import { GENRES, SORT_LABELS, STATUS_LABELS, genreLabel, hasFilters, readSearch, searchAddress } from "./filters.js";

// How many placeholder cards to show while loading (one full page).
const PLACEHOLDER_COUNT = 20;

const form = document.querySelector(".search");
const input = document.querySelector("#search-input");
const status = document.querySelector(".results-status");
const grid = document.querySelector(".results-grid");
const note = document.querySelector(".results-note");

// What this page is showing, read from its address: the search term
// (query, maybe "") and the filters (genres, status, sort).
const current = readSearch(window.location.search);
const { query } = current;
const browsing = query === "";

if (browsing && !hasFilters(current)) {
  // Nothing to search for: the home page is the place to start.
  window.location.replace("/");
} else {
  fillBranding(browsing ? "Browse" : query);
  input.value = query;
  setUpSearchForm();
  addClearButton(form); // after filling in the query, so the × shows right away
  focusSearchOnSlash(input);
  setUpFilters();
  search();
}

// search asks the API for results and shows whatever comes back.
async function search() {
  showPlaceholders();

  let response;
  try {
    response = await fetch(`/api/search${searchAddress(current)}`);
  } catch {
    // The request never got an answer (e.g. the visitor is offline).
    showError("Something went wrong. Try again in a moment.");
    return;
  }

  if (!response.ok) {
    showError(errorMessage(response.status));
    return;
  }

  const data = await response.json();
  renderResults(data);
}

// --- Showing results ----------------------------------------------------

// renderResults fills the grid with one card per result, and sets the
// count above and the note below.
function renderResults({ results, hasNextPage }) {
  grid.replaceChildren(); // remove the placeholders
  grid.removeAttribute("aria-busy");

  if (results.length === 0) {
    status.textContent = noResultsLine();
    return;
  }

  status.textContent = summaryLine(results, hasNextPage);
  for (const manga of results) {
    grid.append(createCard(manga));
  }

  // Below the grid, only when results are cut off.
  if (!hasNextPage) {
    note.textContent = "";
  } else if (browsing) {
    note.textContent = `Only the first ${results.length} are shown. Add a genre or a title to narrow it down.`;
  } else {
    note.textContent = `Only the ${results.length} closest matches are shown. Try a more specific title.`;
  }
}

// noResultsLine is the calm line shown when nothing matched.
function noResultsLine() {
  if (browsing) {
    return "No manga match these filters. Try removing one.";
  }
  if (hasFilters(current)) {
    return `No manga found for “${query}” with these filters. Try removing one.`;
  }
  return `No manga found for “${query}”. Check the spelling, or try the English or Japanese title.`;
}

// createCard builds one result: a link to the title page holding the
// cover, the title, and a small info line.
function createCard(manga) {
  const item = document.createElement("li");

  const link = document.createElement("a");
  link.className = "card";
  // The search and filters go along in the link
  // (/manga/53390?q=berserk&sort=top), so the title page's search icon
  // can lead back to these same results.
  link.href = `/manga/${manga.id}${searchAddress(current)}`;
  if (manga.coverColor) {
    // Used for the placeholder colour while the image loads.
    link.style.setProperty("--card-color", manga.coverColor);
  }

  const cover = document.createElement("div");
  cover.className = "card-cover";
  if (manga.coverUrl) {
    const image = document.createElement("img");
    image.alt = ""; // the title right below says what it is
    image.loading = "lazy"; // only download covers as they scroll into view
    image.decoding = "async";
    image.addEventListener("load", () => image.classList.add("is-loaded"), { once: true });
    image.src = manga.coverUrl;
    cover.append(image);
  }

  const title = document.createElement("p");
  title.className = "card-title";
  title.textContent = manga.title;

  const meta = document.createElement("p");
  meta.className = "card-meta";
  meta.textContent = infoLine(manga);

  link.append(cover, title, meta);
  item.append(link);
  return item;
}

// infoLine builds e.g. "2009 · Manga · Ongoing · ★ 8.4", leaving out any
// part that's missing (year and score are often unknown). "Ongoing" only
// appears for titles still being published; finished ones stay quiet.
//
// On narrow phone cards the line may need to wrap. Non-breaking spaces
// (\u00a0) keep each part whole ("One Shot", "★ 8.4") and keep each "·"
// with the part before it, so the line only ever breaks between parts.
function infoLine({ year, format, status, score }) {
  const parts = [];
  if (year !== null) {
    parts.push(String(year));
  }
  parts.push(format);
  if (status === "Ongoing") {
    parts.push("Ongoing");
  }
  if (score !== null) {
    parts.push(`★ ${score.toFixed(1)}`); // 8 → "8.0"
  }
  return parts.map((part) => part.replaceAll(" ", "\u00a0")).join("\u00a0· ");
}

// summaryLine says only what the cards can't: how many results there are,
// and whether there are more than shown. e.g. "6 results", or
// "20 closest matches" when there are more pages. When browsing, it says
// how they're ordered: "20 top rated manga". (There's no grand total:
// AniList reports 5000 for every search, so it can't be trusted.)
function summaryLine(results, hasMore) {
  const count = results.length;
  if (browsing) {
    return `${count} ${SORT_LABELS[current.sort].toLowerCase()} manga`;
  }
  if (hasMore) {
    return `${count} closest matches`;
  }
  return count === 1 ? "1 result" : `${count} results`;
}

// --- The search line and the filters ------------------------------------

// setUpSearchForm makes a new search from this page keep the chosen
// genres and status (the sort goes back to best match, which suits a new
// title). It adds them to the form as hidden fields, so the browser sends
// them along with the title. With filters on, the title may be left empty
// to browse; otherwise an empty search does nothing.
function setUpSearchForm() {
  for (const genre of current.genres) {
    form.append(hiddenField("genre", genre));
  }
  if (current.status) {
    form.append(hiddenField("status", current.status));
  }

  if (current.genres.length > 0 || current.status) {
    input.required = false;
  } else {
    preventEmptySearch(form);
  }
}

function hiddenField(name, value) {
  const field = document.createElement("input");
  field.type = "hidden";
  field.name = name;
  field.value = value;
  return field;
}

// setUpFilters fills in the filter line and makes each control work.
// Every change goes to a new address (e.g. /search?genre=Romance&sort=top),
// which loads the new results; "back" returns to the previous ones.
function setUpFilters() {
  setUpGenreMenu();
  setUpChoiceMenu("status", STATUS_LABELS, "");

  // "Best match" is only offered when there's a title to match.
  const sorts = { ...SORT_LABELS };
  if (browsing) {
    delete sorts.match;
  }
  setUpChoiceMenu("sort", sorts, browsing ? "popular" : "match");

  closeMenuFromOutside();
}

// goTo opens the results for a changed search.
function goTo(changes) {
  window.location.assign(`/search${searchAddress({ ...current, ...changes })}`);
}

// --- The filter menus ---------------------------------------------------
// All three filters work the same way: a button (its text is the current
// choice; the CSS draws the little arrow) that opens a small menu under it.
// Only one menu is open at a time.

// The filter whose menu is open, if any: { element, button, close }.
let openFilter = null;

// setUpMenu makes a filter's button open and close its menu, and returns
// the button. onClose (optional) runs whenever the menu closes.
function setUpMenu(name, onClose) {
  const element = document.querySelector(`[data-filter="${name}"]`);
  const button = element.querySelector(".filter-button");
  const menu = element.querySelector(".filter-menu");

  const close = () => {
    menu.hidden = true;
    button.setAttribute("aria-expanded", "false");
    openFilter = null;
    onClose?.();
  };
  const open = () => {
    openFilter?.close(); // close any other menu first
    menu.hidden = false;
    button.setAttribute("aria-expanded", "true");
    openFilter = { element, button, close };
  };

  button.addEventListener("click", () => (menu.hidden ? open() : close()));
  return button;
}

// closeMenuFromOutside closes the open menu when you click anywhere outside
// it, or press Escape (which also puts the keyboard back on its button).
function closeMenuFromOutside() {
  document.addEventListener("click", (event) => {
    if (openFilter && !openFilter.element.contains(event.target)) {
      openFilter.close();
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && openFilter) {
      const { button } = openFilter;
      openFilter.close();
      button.focus();
    }
  });
}

// setUpChoiceMenu fills a pick-one menu (status or sort) with its choices.
// The current one is marked (aria-pressed; the CSS draws a tick), and
// picking a different one opens its results straight away. The button
// shows the current choice, dim for the default and white otherwise.
function setUpChoiceMenu(name, labels, defaultValue) {
  const button = setUpMenu(name);
  const menu = document.querySelector(`#${name}-menu`);

  button.textContent = labels[current[name]];
  button.classList.toggle("is-chosen", current[name] !== defaultValue);

  for (const [value, label] of Object.entries(labels)) {
    const choice = document.createElement("button");
    choice.type = "button";
    choice.className = "choice";
    choice.textContent = label;
    choice.setAttribute("aria-pressed", String(value === current[name]));
    choice.addEventListener("click", () => {
      if (value === current[name]) {
        openFilter?.close(); // already showing this one
      } else {
        goTo({ [name]: value });
      }
    });

    const item = document.createElement("li");
    item.append(choice);
    menu.append(item);
  }
}

// setUpGenreMenu fills the genre menu with a checkbox per genre. Ticking
// boxes doesn't reload anything yet, so several can be picked in a row;
// the new results open when the menu closes, if the choice changed.
function setUpGenreMenu() {
  const menu = document.querySelector("#genre-menu");
  const options = menu.querySelector(".genre-options");
  const clear = menu.querySelector(".genre-clear");

  for (const genre of GENRES) {
    const label = document.createElement("label");
    label.className = "genre-option";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.value = genre;
    box.checked = current.genres.includes(genre);
    label.append(box, genre);
    options.append(label);
  }

  const boxes = [...options.querySelectorAll("input")];
  const ticked = () => boxes.filter((box) => box.checked).map((box) => box.value);
  const showClear = () => { clear.hidden = ticked().length === 0; };
  showClear();
  options.addEventListener("change", showClear);

  clear.addEventListener("click", () => {
    boxes.forEach((box) => { box.checked = false; });
    showClear();
    boxes[0].focus(); // keep focus inside the menu, now "Clear" is hidden
  });

  const button = setUpMenu("genre", () => {
    const picked = ticked();
    const changed = picked.length !== current.genres.length || picked.some((genre) => !current.genres.includes(genre));
    if (changed) {
      goTo({ genres: picked });
    }
  });
  button.textContent = genreLabel(current.genres);
  button.classList.toggle("is-chosen", current.genres.length > 0);
}

// --- Loading and errors -------------------------------------------------

// showPlaceholders fills the grid with dark, gently shimmering cards while
// the results are on their way.
function showPlaceholders() {
  status.textContent = "";
  note.textContent = "";
  grid.setAttribute("aria-busy", "true"); // tells screen readers it's loading
  grid.replaceChildren();

  for (let i = 0; i < PLACEHOLDER_COUNT; i++) {
    const item = document.createElement("li");
    item.className = "card card--placeholder";
    item.setAttribute("aria-hidden", "true");
    item.innerHTML = '<div class="card-cover"></div><div class="card-line"></div><div class="card-line card-line--short"></div>';
    grid.append(item);
  }
}

// showError replaces the grid with one calm line of text.
function showError(message) {
  grid.replaceChildren();
  grid.removeAttribute("aria-busy");
  status.textContent = message;
}
