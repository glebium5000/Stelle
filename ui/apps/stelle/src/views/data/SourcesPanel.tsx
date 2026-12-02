import {
  Button,
  Columns3,
  Database,
  FileSpreadsheet,
  FileText,
  formatCount,
  Plus,
  RefreshCw,
  Sheet,
  Table2,
  Tooltip,
  Tree,
  type TreeNode,
  View,
} from "@stelle/ui";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo, useState } from "react";
import type { DescribeTableOut, ListSourcesOut, SourceInfo, TableInfo } from "../../api/types";
import { quoteIdent } from "../../data/sql";
import { describeKey, describeTable, SOURCES_KEY } from "./useSchema";

const KIND_ICON: Record<string, React.ReactNode> = {
  csv: <FileText />,
  tsv: <FileText />,
  json: <FileText />,
  ndjson: <FileText />,
  parquet: <Sheet />,
  excel: <FileSpreadsheet />,
  postgres: <Database />,
  mysql: <Database />,
  sqlite: <Database />,
  table: <Table2 />,
};

function sourceDetail(source: SourceInfo): string {
  if (source.status === "unavailable") return "unavailable";
  if (source.mode) return `${source.kind}, ${source.mode === "link" ? "linked" : "imported"}`;
  return source.kind;
}

function tableNode(t: TableInfo, described: DescribeTableOut | undefined): TreeNode {
  return {
    id: `t:${t.name}`,
    text: t.name,
    label: t.name.split(".").pop(),
    icon: t.type === "view" ? <View /> : <Table2 />,
    meta: t.row_count === null ? undefined : formatCount(t.row_count),
    hasChildren: true,
    children: described?.columns.map((c) => ({
      id: `c:${t.name}.${c.name}`,
      text: `${c.name} ${c.type}`,
      label: c.name,
      icon: <Columns3 />,
      meta: c.type.toLowerCase(),
      tone: "normal",
    })),
  };
}

/** How a table is written in SQL: plain if it can be, quoted otherwise. */
export function tableRef(name: string): string {
  return name
    .split(".")
    .map((part) => (/^[a-z_][a-z0-9_]*$/.test(part) ? part : quoteIdent(part)))
    .join(".");
}

export function SourcesPanel({
  data,
  loading,
  error,
  onAdd,
  onQueryTable,
}: {
  data: ListSourcesOut | undefined;
  loading: boolean;
  error: Error | null;
  onAdd: () => void;
  onQueryTable: (table: string) => void;
}) {
  const queryClient = useQueryClient();
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  // Bumped when a table's columns arrive, so the tree reads the cache again.
  const [columnsLoaded, rerender] = useState(0);

  const onExpandedChange = useCallback(
    (id: string, open: boolean) => {
      setExpanded((prev) => {
        const next = new Set(prev);
        if (open) next.add(id);
        else next.delete(id);
        return next;
      });
      if (open && id.startsWith("t:")) {
        const table = id.slice(2);
        void queryClient
          .fetchQuery({
            queryKey: describeKey(table),
            queryFn: () => describeTable(table),
            staleTime: 60_000,
          })
          .then(() => rerender((n) => n + 1))
          .catch(() => rerender((n) => n + 1));
      }
    },
    [queryClient],
  );

  // `expanded` and `columnsLoaded` change when columns can appear, and the cache read
  // has to run again then.
  // biome-ignore lint/correctness/useExhaustiveDependencies: see above
  const nodes = useMemo<TreeNode[]>(() => {
    if (!data) return [];
    const described = (name: string) =>
      queryClient.getQueryData<DescribeTableOut>(describeKey(name));
    const list: TreeNode[] = data.sources.map((source) => {
      // A file source has one table with its own name: show the columns straight under it.
      const only = source.tables.length === 1 ? source.tables[0] : undefined;
      const single = only && only.name === source.name ? only : undefined;
      const base: TreeNode = single
        ? { ...tableNode(single, described(single.name)), icon: KIND_ICON[source.kind] }
        : {
            id: `s:${source.name}`,
            text: source.name,
            label: source.name,
            icon: KIND_ICON[source.kind] ?? <Database />,
            hasChildren: source.tables.length > 0,
            children: source.tables.map((t) => tableNode(t, described(t.name))),
          };
      return {
        ...base,
        text: source.error ? `${source.name}: ${source.error}` : base.text,
        meta: base.meta ?? sourceDetail(source),
        tone: source.status === "unavailable" ? "danger" : "normal",
      };
    });
    for (const t of data.other_tables) list.push(tableNode(t, described(t.name)));
    return list;
  }, [data, queryClient, expanded, columnsLoaded]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-8 shrink-0 items-center gap-1 border-line border-b px-2">
        <span className="font-medium text-muted text-xs">
          {data ? `${data.sources.length} ${data.sources.length === 1 ? "source" : "sources"}` : ""}
        </span>
        <div className="ml-auto flex gap-0.5">
          <Tooltip content="Refresh sources">
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="Refresh sources"
              onClick={() => void queryClient.invalidateQueries({ queryKey: SOURCES_KEY })}
            >
              <RefreshCw />
            </Button>
          </Tooltip>
          <Tooltip content="Add source">
            <Button variant="ghost" size="icon-sm" aria-label="Add source" onClick={onAdd}>
              <Plus />
            </Button>
          </Tooltip>
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        {error ? (
          <p className="p-3 text-danger text-sm" role="alert">
            {error.message}
          </p>
        ) : loading ? (
          <p className="p-3 text-muted text-sm">Loading sources.</p>
        ) : nodes.length === 0 ? (
          <div className="flex flex-col items-start gap-2 p-3 text-muted text-sm">
            <p>No sources yet. Add a file from this workspace or connect a database.</p>
            <Button size="sm" onClick={onAdd}>
              <Plus /> Add source
            </Button>
          </div>
        ) : (
          <Tree
            label="Sources, tables and columns"
            nodes={nodes}
            expanded={expanded}
            onExpandedChange={onExpandedChange}
            onActivate={(node) => {
              if (node.id.startsWith("t:")) onQueryTable(node.id.slice(2));
              else onExpandedChange(node.id, !expanded.has(node.id));
            }}
          />
        )}
      </div>
    </div>
  );
}
