/** Turning `data_explain_sql` output into the explain panel's rows, and its offsets into editor positions. */

import type { ExplainItem, ExplainOut, QueryExplain } from "../api/types";

/**
 * Explain's offsets count Unicode code points, like Python strings. The editor counts
 * UTF-16 code units, which differ once the SQL holds a character outside the Basic
 * Multilingual Plane, such as an emoji. Returns a function from one to the other.
 */
export function codePointToUtf16(text: string): (offset: number) => number {
  // Most SQL has no surrogate pairs, and then the offsets are the same.
  if (!/[\uD800-\uDBFF]/.test(text)) return (offset) => offset;
  const positions: number[] = [];
  let unit = 0;
  for (const char of text) {
    positions.push(unit);
    unit += char.length;
  }
  positions.push(unit);
  return (offset) => positions[Math.max(0, Math.min(offset, positions.length - 1))] ?? unit;
}

export type ExplainRow = {
  key: string;
  /** Short name for the part: a table, `left join`, `where`, an output name. */
  title: string;
  sentence: string;
  text: string;
  start: number;
  end: number;
};

export type ExplainSection = {
  key: string;
  title: string;
  /** Sections inside a CTE, a set operation's branch or a subquery are indented. */
  depth: number;
  rows: ExplainRow[];
};

function row(key: string, title: string, item: ExplainItem): ExplainRow {
  return {
    key,
    title,
    sentence: item.sentence,
    text: item.text,
    start: item.start,
    end: item.end,
  };
}

/**
 * A query's parts in reading order: its CTEs (each with its own breakdown), then the
 * tables it reads, joins, filters, grouping, windows, order and limit, set operations,
 * subqueries and output columns. Empty sections are left out.
 */
export function explainSections(query: QueryExplain, depth = 0, prefix = "q"): ExplainSection[] {
  const sections: ExplainSection[] = [];
  const add = (key: string, title: string, rows: ExplainRow[]) => {
    if (rows.length) sections.push({ key: `${prefix}.${key}`, title, depth, rows });
  };

  query.ctes.forEach((cte, i) => {
    add(`cte${i}`, cte.recursive ? "Recursive CTE" : "CTE", [
      row(`${prefix}.cte${i}`, cte.name, cte),
    ]);
    sections.push(...explainSections(cte.query, depth + 1, `${prefix}.cte${i}`));
  });

  add(
    "tables",
    "Reads",
    query.tables.map((t, i) =>
      row(`${prefix}.t${i}`, t.alias && t.alias !== t.name ? `${t.name} ${t.alias}` : t.name, t),
    ),
  );
  add(
    "joins",
    "Joins",
    query.joins.map((j, i) => row(`${prefix}.j${i}`, `${j.join_type} join ${j.right}`, j)),
  );
  add(
    "filters",
    "Filters",
    query.filters.map((f, i) => row(`${prefix}.f${i}`, f.clause, f)),
  );
  add("group", "Grouping", [
    ...query.group_by.map((g, i) => row(`${prefix}.g${i}`, "group by", g)),
    ...query.aggregates.map((a, i) =>
      row(`${prefix}.a${i}`, a.distinct ? `${a.function} distinct` : a.function, a),
    ),
  ]);
  add(
    "windows",
    "Windows",
    query.windows.map((w, i) => row(`${prefix}.w${i}`, w.function, w)),
  );
  add("order", "Order and limit", [
    ...query.order_by.map((o, i) =>
      row(`${prefix}.o${i}`, o.descending ? "order, descending" : "order", o),
    ),
    ...(query.limit ? [row(`${prefix}.limit`, "limit", query.limit)] : []),
    ...(query.offset ? [row(`${prefix}.offset`, "offset", query.offset)] : []),
  ]);
  add(
    "sets",
    "Combines",
    query.set_operations.map((s, i) => row(`${prefix}.s${i}`, s.operator, s)),
  );
  query.branches.forEach((branch, i) => {
    sections.push({
      key: `${prefix}.b${i}`,
      title: `Branch ${i + 1}`,
      depth,
      rows: [
        {
          key: `${prefix}.b${i}.query`,
          title: branch.kind,
          sentence: branch.sentence,
          text: "",
          start: branch.start,
          end: branch.end,
        },
      ],
    });
    sections.push(...explainSections(branch, depth + 1, `${prefix}.b${i}`));
  });
  query.subqueries.forEach((sub, i) => {
    add(`sub${i}`, `Subquery in ${sub.location}`, [
      row(`${prefix}.sub${i}`, sub.correlated ? `${sub.kind}, correlated` : sub.kind, sub),
    ]);
    sections.push(...explainSections(sub.query, depth + 1, `${prefix}.sub${i}`));
  });
  add(
    "outputs",
    "Outputs",
    query.outputs.map((o, i) => row(`${prefix}.out${i}`, o.name, o)),
  );
  return sections;
}

/** Every row the panel shows for an explain result. */
export function explainRows(out: ExplainOut): ExplainRow[] {
  const query = out.statement?.query;
  return query ? explainSections(query).flatMap((s) => s.rows) : [];
}

/** `Keeps rows where `amount` is over 1000.` as text and code parts. */
export function sentenceParts(sentence: string): { code: boolean; text: string }[] {
  return sentence
    .split("`")
    .map((text, i) => ({ code: i % 2 === 1, text }))
    .filter((p) => p.text !== "");
}

/** Where an explained part sits in the editor: the statement's start plus the part's offsets. */
export function editorRange(
  explained: { sql: string; base: number },
  start: number,
  end: number,
): { from: number; to: number } {
  const toUtf16 = codePointToUtf16(explained.sql);
  return { from: explained.base + toUtf16(start), to: explained.base + toUtf16(end) };
}

/** The workspace tables a statement reads, through its CTEs, subqueries and branches. */
export function sourceTables(out: ExplainOut): string[] {
  const found = new Set<string>();
  const walk = (query: QueryExplain) => {
    for (const t of query.tables) {
      if (t.qualified && t.source_kind !== "cte") found.add(t.qualified);
    }
    for (const cte of query.ctes) walk(cte.query);
    for (const sub of query.subqueries) walk(sub.query);
    for (const branch of query.branches) walk(branch);
  };
  if (out.statement?.query) walk(out.statement.query);
  return [...found];
}
