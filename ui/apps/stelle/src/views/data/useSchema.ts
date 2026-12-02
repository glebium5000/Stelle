import type { SQLNamespace } from "@stelle/ui";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { callAction } from "../../api/client";
import type { DescribeTableOut, SchemaOut, SchemaTable } from "../../api/types";

export const SOURCES_KEY = ["data", "schema"] as const;
export const describeKey = (table: string) => ["data", "describe", table] as const;

/** Every source, table and column in one call. */
export function useSources() {
  return useQuery({
    queryKey: SOURCES_KEY,
    queryFn: () => callAction<SchemaOut>("data_schema"),
  });
}

export function describeTable(table: string) {
  return callAction<DescribeTableOut>("data_describe_table", { table });
}

export function allTables(data: SchemaOut | undefined): SchemaTable[] {
  if (!data) return [];
  const seen = new Map<string, SchemaTable>();
  for (const source of data.sources) for (const t of source.tables) seen.set(t.name, t);
  for (const t of data.other_tables) seen.set(t.name, t);
  return [...seen.values()];
}

function insert(ns: Record<string, unknown>, path: string[], columns: SQLNamespace): void {
  const [head, ...rest] = path;
  if (!head) return;
  if (rest.length === 0) {
    ns[head] = columns;
    return;
  }
  const child = (ns[head] ?? {}) as Record<string, unknown>;
  ns[head] = child;
  insert(child, rest, columns);
}

/** Table and column names for autocomplete, from the schema. */
export function completionSchema(data: SchemaOut | undefined): SQLNamespace {
  const ns: Record<string, unknown> = {};
  for (const t of allTables(data)) {
    const columns = (t.columns ?? []).map((c) => ({
      label: c.name,
      detail: c.type.toLowerCase(),
      type: "property",
    }));
    insert(ns, t.name.split("."), columns);
  }
  return ns as SQLNamespace;
}

export function useCompletionSchema(data: SchemaOut | undefined): SQLNamespace {
  return useMemo(() => completionSchema(data), [data]);
}
