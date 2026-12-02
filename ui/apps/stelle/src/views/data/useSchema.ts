import type { SQLNamespace } from "@stelle/ui";
import { useQueries, useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { callAction } from "../../api/client";
import type { DescribeTableOut, ListSourcesOut, TableInfo } from "../../api/types";

export const SOURCES_KEY = ["data", "sources"] as const;
export const describeKey = (table: string) => ["data", "describe", table] as const;

/** Columns are fetched up front for at most this many workspace tables. */
const EAGER_TABLES = 40;

export function useSources() {
  return useQuery({
    queryKey: SOURCES_KEY,
    queryFn: () => callAction<ListSourcesOut>("data_list_sources"),
  });
}

export function describeTable(table: string) {
  return callAction<DescribeTableOut>("data_describe_table", { table });
}

export function allTables(data: ListSourcesOut | undefined): TableInfo[] {
  if (!data) return [];
  const seen = new Map<string, TableInfo>();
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

/**
 * Table and column names for autocomplete. Workspace tables get their columns right
 * away; tables in attached databases get them once someone opens them in the tree.
 */
export function useCompletionSchema(data: ListSourcesOut | undefined): SQLNamespace {
  const tables = allTables(data);
  const eager = tables.filter((t) => !t.name.includes(".")).slice(0, EAGER_TABLES);
  const described = useQueries({
    queries: eager.map((t) => ({
      queryKey: describeKey(t.name),
      queryFn: () => describeTable(t.name),
      staleTime: 60_000,
    })),
  });
  const key = described.map((d) => d.dataUpdatedAt).join(",");
  // biome-ignore lint/correctness/useExhaustiveDependencies: `key` stands in for the query results
  return useMemo(() => {
    const ns: Record<string, unknown> = {};
    const byName = new Map(described.flatMap((d) => (d.data ? [[d.data.table, d.data]] : [])));
    for (const t of tables) {
      const info = byName.get(t.name);
      const columns = info
        ? info.columns.map((c) => ({
            label: c.name,
            detail: c.type.toLowerCase(),
            type: "property",
          }))
        : [];
      insert(ns, t.name.split("."), columns);
    }
    return ns as SQLNamespace;
  }, [data, key]);
}
