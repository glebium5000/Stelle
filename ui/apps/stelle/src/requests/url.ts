import type { Row } from "./types";

/**
 * The URL bar and the Params table show the same thing. A request file keeps `url` and
 * `query` apart, and the engine adds the query rows to the URL when it sends.
 *
 * The bar shows the URL with the enabled rows after it. Editing the bar moves its query
 * string into the rows and leaves the URL without one; disabled rows stay as they were.
 * Editing the rows changes only the rows. A file whose URL holds a query string is left
 * alone until the bar is edited, so opening and saving it changes nothing.
 *
 * Values are kept as written: `{{variables}}` aren't encoded, and the engine encodes
 * what it sends.
 */

function decode(text: string): string {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}

/** Split `a=1&b` into rows. A `%xx` escape is decoded, since the engine encodes again. */
export function parseQuery(query: string): Row[] {
  if (!query) return [];
  return query
    .split("&")
    .filter((pair) => pair !== "")
    .map((pair) => {
      const at = pair.indexOf("=");
      const name = at === -1 ? pair : pair.slice(0, at);
      const value = at === -1 ? "" : pair.slice(at + 1);
      return { name: decode(name), value: decode(value) };
    });
}

function enabled(row: Row): boolean {
  return row.enabled !== false;
}

function pair(row: Row): string {
  return row.value === "" ? row.name : `${row.name}=${row.value}`;
}

/** What the URL bar shows: the URL, then the enabled rows. A `#fragment` stays last. */
export function composeUrl(url: string, query: readonly Row[]): string {
  const rows = query.filter((r) => enabled(r) && r.name !== "").map(pair);
  if (rows.length === 0) return url;
  const hashAt = url.indexOf("#");
  const base = hashAt === -1 ? url : url.slice(0, hashAt);
  const hash = hashAt === -1 ? "" : url.slice(hashAt);
  const joiner = base.includes("?") ? (base.endsWith("?") || base.endsWith("&") ? "" : "&") : "?";
  return `${base}${joiner}${rows.join("&")}${hash}`;
}

/**
 * The URL and rows after the bar is edited to `text`: the query string becomes the enabled
 * rows, in order, and the disabled rows follow.
 */
export function fromBar(text: string, query: readonly Row[]): { url: string; query: Row[] } {
  const hashAt = text.indexOf("#");
  const beforeHash = hashAt === -1 ? text : text.slice(0, hashAt);
  const hash = hashAt === -1 ? "" : text.slice(hashAt);
  const qAt = beforeHash.indexOf("?");
  const base = qAt === -1 ? beforeHash : beforeHash.slice(0, qAt);
  const parsed = qAt === -1 ? [] : parseQuery(beforeHash.slice(qAt + 1));
  const disabled = query.filter((r) => !enabled(r));
  return { url: `${base}${hash}`, query: [...parsed, ...disabled] };
}

/** The `{{names}}` used in a text, in order, without repeats. Secrets come as `secret:x`. */
export function variablesIn(text: string): string[] {
  const seen: string[] = [];
  for (const match of text.matchAll(/\{\{\s*([A-Za-z_$][\w.:-]*)\s*\}\}/g)) {
    const name = match[1] ?? "";
    if (name && !seen.includes(name)) seen.push(name);
  }
  return seen;
}
