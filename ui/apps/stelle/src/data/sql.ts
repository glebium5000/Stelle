/** SQL text helpers for the editor and the result grid. No parsing beyond quotes and comments. */

export type Span = { sql: string; from: number; to: number };

/** Statement boundaries: positions of `;` that aren't inside a string, identifier or comment. */
function separators(text: string): number[] {
  const out: number[] = [];
  let i = 0;
  while (i < text.length) {
    const c = text[i];
    const next = text[i + 1];
    if (c === "-" && next === "-") {
      const end = text.indexOf("\n", i);
      i = end === -1 ? text.length : end + 1;
    } else if (c === "/" && next === "*") {
      const end = text.indexOf("*/", i + 2);
      i = end === -1 ? text.length : end + 2;
    } else if (c === "'" || c === '"') {
      let j = i + 1;
      while (j < text.length) {
        if (text[j] === c) {
          if (text[j + 1] === c) j += 2;
          else break;
        } else j += 1;
      }
      i = j + 1;
    } else if (c === "$" && next === "$") {
      const end = text.indexOf("$$", i + 2);
      i = end === -1 ? text.length : end + 2;
    } else {
      if (c === ";") out.push(i);
      i += 1;
    }
  }
  return out;
}

function trimmed(text: string, from: number, to: number): Span {
  const raw = text.slice(from, to);
  const start = raw.length - raw.trimStart().length;
  const sql = raw.trim();
  return { sql, from: from + start, to: from + start + sql.length };
}

/** Every statement in the text, without the separating semicolons. Empty ones are skipped. */
export function statements(text: string): Span[] {
  const out: Span[] = [];
  let start = 0;
  for (const at of [...separators(text), text.length]) {
    const span = trimmed(text, start, at);
    if (span.sql && !isOnlyComments(span.sql)) out.push(span);
    start = at + 1;
  }
  return out;
}

function isOnlyComments(sql: string): boolean {
  return stripLeadingComments(sql) === "";
}

/**
 * The statement under the cursor. A cursor just after a `;`, or on a blank line after
 * one, belongs to the statement before it.
 */
export function statementAt(text: string, cursor: number): Span | null {
  const all = statements(text);
  if (all.length === 0) return null;
  const inside = all.find((s) => cursor >= s.from && cursor <= s.to + 1);
  if (inside) return inside;
  const before = all.filter((s) => s.to <= cursor);
  return before[before.length - 1] ?? all[0] ?? null;
}

/** The selected text if there is any, otherwise the statement under the cursor. */
export function sqlToRun(text: string, from: number, to: number): Span | null {
  if (to > from) {
    const span = trimmed(text, from, to);
    const sql = span.sql.replace(/;\s*$/, "");
    return sql ? { ...span, sql, to: span.from + sql.length } : null;
  }
  return statementAt(text, from);
}

export function stripLeadingComments(sql: string): string {
  let s = sql.trimStart();
  for (;;) {
    if (s.startsWith("--")) {
      const end = s.indexOf("\n");
      s = end === -1 ? "" : s.slice(end + 1).trimStart();
    } else if (s.startsWith("/*")) {
      const end = s.indexOf("*/");
      s = end === -1 ? "" : s.slice(end + 2).trimStart();
    } else return s;
  }
}

/** Whether the grid can sort and filter this query by wrapping it in another SELECT. */
export function canWrap(sql: string): boolean {
  const head = stripLeadingComments(sql).slice(0, 20).toUpperCase();
  return /^(SELECT|WITH|VALUES|FROM|TABLE)\b/.test(head) || head.startsWith("(");
}

export const quoteIdent = (name: string) => `"${name.replaceAll('"', '""')}"`;
export const quoteString = (value: string) => `'${value.replaceAll("'", "''")}'`;

export type SortKey = { column: number; desc: boolean };

export type FilterOp =
  | "="
  | "!="
  | "<"
  | "<="
  | ">"
  | ">="
  | "contains"
  | "starts_with"
  | "is_null"
  | "not_null";

export type Filter = { column: string; op: FilterOp; value: string; numeric: boolean };

export const FILTER_OPS: { op: FilterOp; label: string; needsValue: boolean }[] = [
  { op: "=", label: "equals", needsValue: true },
  { op: "!=", label: "doesn't equal", needsValue: true },
  { op: "contains", label: "contains", needsValue: true },
  { op: "starts_with", label: "starts with", needsValue: true },
  { op: ">", label: "greater than", needsValue: true },
  { op: ">=", label: "at least", needsValue: true },
  { op: "<", label: "less than", needsValue: true },
  { op: "<=", label: "at most", needsValue: true },
  { op: "is_null", label: "is empty (null)", needsValue: false },
  { op: "not_null", label: "isn't null", needsValue: false },
];

function literal(value: string, numeric: boolean): string {
  const trimmedValue = value.trim();
  if (numeric && /^-?\d+(\.\d+)?([eE][-+]?\d+)?$/.test(trimmedValue)) return trimmedValue;
  return quoteString(value);
}

export function filterSql(filter: Filter): string {
  const col = quoteIdent(filter.column);
  switch (filter.op) {
    case "is_null":
      return `${col} IS NULL`;
    case "not_null":
      return `${col} IS NOT NULL`;
    case "contains":
      return `contains(lower(CAST(${col} AS VARCHAR)), lower(${quoteString(filter.value)}))`;
    case "starts_with":
      return `starts_with(CAST(${col} AS VARCHAR), ${quoteString(filter.value)})`;
    default:
      return `${col} ${filter.op} ${literal(filter.value, filter.numeric)}`;
  }
}

/**
 * Sort and filter a whole result on the server by wrapping the query:
 * `SELECT * FROM (<query>) WHERE ... ORDER BY 3 DESC`. Sorting uses column positions,
 * so duplicate column names still sort correctly.
 */
export function wrapQuery(sql: string, sort: SortKey[], filters: Filter[]): string {
  if (sort.length === 0 && filters.length === 0) return sql;
  const inner = sql.trim().replace(/;\s*$/, "");
  const parts = [`SELECT * FROM (\n${inner}\n) AS q`];
  if (filters.length > 0) parts.push(`WHERE ${filters.map(filterSql).join("\n  AND ")}`);
  if (sort.length > 0) {
    parts.push(
      `ORDER BY ${sort.map((s) => `${s.column + 1} ${s.desc ? "DESC" : "ASC"}`).join(", ")}`,
    );
  }
  return parts.join("\n");
}

/**
 * Where in `sql` an error message points, if it names something: DuckDB quotes the
 * token or name it trips on (`syntax error at or near "FORM"`, `column "amout" not found`).
 */
export function errorRange(message: string, sql: string): { from: number; to: number } | null {
  const candidates: string[] = [];
  for (const match of message.matchAll(/"([^"]{1,200})"/g)) {
    if (match[1]) candidates.push(match[1]);
  }
  const named = /(?:Table|View|Schema|Function|Column) with name ([A-Za-z_][\w.]*)/i.exec(message);
  if (named?.[1]) candidates.push(named[1]);
  for (const token of candidates) {
    const escaped = token.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const word = /^\w/.test(token) && /\w$/.test(token);
    const re = new RegExp(word ? `\\b${escaped}\\b` : escaped, "i");
    const found = re.exec(sql);
    if (found) return { from: found.index, to: found.index + token.length };
  }
  return null;
}
