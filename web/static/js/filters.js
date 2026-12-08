// The search filters (genre, status, sort): what can be chosen, what each
// choice is called on the page, and how choices are read from and written
// to the page's address (/search?q=...&genre=Romance&status=finished&sort=top).
// The address is the only place filters are kept, so a filtered page can
// be shared, bookmarked, or returned to with "back".

// The genres a visitor can pick, spelled exactly as AniList spells them.
// The same list is in anilist.py (GENRES), which rejects anything else:
// keep the two in step. Ecchi and Hentai are left out on purpose (see the
// comment there).
export const GENRES = [
  "Action", "Adventure", "Comedy", "Drama", "Fantasy", "Horror",
  "Mahou Shoujo", "Mecha", "Music", "Mystery", "Psychological", "Romance",
  "Sci-Fi", "Slice of Life", "Sports", "Supernatural", "Thriller",
];

// Each status the API accepts, and what the page calls it. "" means any.
export const STATUS_LABELS = {
  "": "Any status",
  ongoing: "Ongoing",
  finished: "Finished",
  hiatus: "On hiatus",
  upcoming: "Not yet released",
  cancelled: "Cancelled",
};

// Each sort the API accepts, and what the page calls it. "Best match" only
// makes sense when there's a title to match.
export const SORT_LABELS = {
  match: "Best match",
  popular: "Popular",
  top: "Top rated",
  trending: "Trending",
  newest: "Newest",
};

// readSearch reads the search and filters from an address's "?..." part.
// Anything the page doesn't know (a misspelt genre, say) is dropped, so
// the controls only ever show real choices. The sort falls back to the
// same default the API uses: best match for a title, popular otherwise.
export function readSearch(addressSearch) {
  const params = new URLSearchParams(addressSearch);
  const query = params.get("q")?.trim() ?? "";
  const genres = params.getAll("genre").filter((genre) => GENRES.includes(genre));
  const status = params.get("status") in STATUS_LABELS ? params.get("status") : "";

  let sort = params.get("sort") ?? "";
  if (!(sort in SORT_LABELS) || (sort === "match" && !query)) {
    sort = defaultSort(query);
  }
  return { query, genres: [...new Set(genres)], status, sort };
}

// defaultSort is the sort used when none is chosen.
export function defaultSort(query) {
  return query ? "match" : "popular";
}

// hasFilters reports whether anything besides the title narrows or orders
// the results (a sort only counts if it isn't the default).
export function hasFilters({ query, genres, status, sort }) {
  return genres.length > 0 || status !== "" || sort !== defaultSort(query);
}

// searchAddress builds the "?..." part of an address for a search, leaving
// out whatever isn't set, e.g. "?genre=Romance&sort=top".
export function searchAddress({ query, genres, status, sort }) {
  const params = new URLSearchParams();
  if (query) {
    params.set("q", query);
  }
  for (const genre of genres) {
    params.append("genre", genre);
  }
  if (status) {
    params.set("status", status);
  }
  if (sort !== defaultSort(query)) {
    params.set("sort", sort);
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

// genreLabel is what the genre control says: "Any genre", "Romance",
// "Romance, Sports", or "3 genres" once the names would get too long.
export function genreLabel(genres) {
  if (genres.length === 0) {
    return "Any genre";
  }
  if (genres.length <= 2) {
    return genres.join(", ");
  }
  return `${genres.length} genres`;
}
