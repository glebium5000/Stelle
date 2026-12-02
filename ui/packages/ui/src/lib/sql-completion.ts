import type { Completion, CompletionContext, CompletionResult } from "@codemirror/autocomplete";
import type { SQLNamespace } from "@codemirror/lang-sql";

type Columns = Map<string, Completion[]>;

function toCompletion(item: Completion | string): Completion {
  return typeof item === "string" ? { label: item, type: "property" } : item;
}

/** Every table in a completion schema, by full dotted name and by its last part. */
export function tableColumns(schema: SQLNamespace | undefined): Columns {
  const out: Columns = new Map();
  const walk = (ns: SQLNamespace, path: string[]) => {
    if (Array.isArray(ns)) {
      const columns = (ns as readonly (Completion | string)[]).map(toCompletion);
      const full = path.join(".").toLowerCase();
      out.set(full, columns);
      const last = path[path.length - 1]?.toLowerCase();
      if (last && !out.has(last)) out.set(last, columns);
      return;
    }
    if ("self" in ns && "children" in ns) {
      walk(ns.children as SQLNamespace, path);
      return;
    }
    for (const [name, child] of Object.entries(ns as Record<string, SQLNamespace>)) {
      walk(child, [...path, name]);
    }
  };
  if (schema) walk(schema, []);
  return out;
}

const TABLE_REF =
  /\b(?:from|join)\s+((?:"[^"]+"|[A-Za-z_][\w$]*)(?:\s*\.\s*(?:"[^"]+"|[A-Za-z_][\w$]*))*)/gi;

/** Table names after FROM and JOIN in a statement, lower-cased, quotes removed. */
export function referencedTables(sql: string): string[] {
  const names: string[] = [];
  for (const match of sql.matchAll(TABLE_REF)) {
    const raw = match[1];
    if (raw) names.push(raw.replace(/\s+/g, "").replaceAll('"', "").toLowerCase());
  }
  return names;
}

function statementAround(doc: string, pos: number): string {
  const start = doc.lastIndexOf(";", pos - 1) + 1;
  const end = doc.indexOf(";", pos);
  return doc.slice(start, end === -1 ? doc.length : end);
}

/**
 * Columns of the tables the current statement reads, wherever the cursor is, so
 * `SELECT am|` completes `amount` once the statement says `FROM transactions`.
 * CodeMirror's own SQL completion only offers columns after `table.`.
 */
export function columnCompletion(getSchema: () => SQLNamespace | undefined) {
  return (context: CompletionContext): CompletionResult | null => {
    const word = context.matchBefore(/[A-Za-z_][\w$]*/);
    if (!word && !context.explicit) return null;
    const before = context.state.doc.sliceString(
      Math.max(0, (word?.from ?? context.pos) - 1),
      word?.from ?? context.pos,
    );
    if (before === ".") return null;
    const sql = statementAround(context.state.doc.toString(), context.pos);
    const columns = tableColumns(getSchema());
    const seen = new Set<string>();
    const options: Completion[] = [];
    for (const table of referencedTables(sql)) {
      for (const column of columns.get(table) ?? []) {
        if (seen.has(column.label)) continue;
        seen.add(column.label);
        options.push({ ...column, boost: 2 });
      }
    }
    if (options.length === 0) return null;
    return { from: word?.from ?? context.pos, options, validFor: /^[\w$]*$/ };
  };
}
