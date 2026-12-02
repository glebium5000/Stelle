import {
  Button,
  ChartColumn,
  Columns3,
  type ColumnVisibilityState,
  DataGrid,
  Download,
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  formatCount,
  formatDuration,
  type SortingState,
  Square,
} from "@stelle/ui";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { callAction } from "../../api/client";
import type { ExplainOut } from "../../api/types";
import { sourceTables } from "../../data/explain";
import { canWrap, type Filter, type SortKey } from "../../data/sql";
import { runFor, useWorkbench } from "../../data/store";
import { AddFilter, FilterChips } from "./FilterBar";
import { useResultPages } from "./useResultPages";

function Elapsed({ startedAt }: { startedAt: number }) {
  const [now, setNow] = useState(() => performance.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(performance.now()), 100);
    return () => window.clearInterval(timer);
  }, []);
  return <span className="tabular">{formatDuration(Math.max(now - startedAt, 0) / 1000)}</span>;
}

/** Profile one of the tables the result's query reads. Explain finds them when the menu opens. */
function ProfileMenu({ sql, onProfile }: { sql: string; onProfile: (table: string) => void }) {
  const [open, setOpen] = useState(false);
  const tables = useQuery({
    queryKey: ["data", "result-tables", sql],
    queryFn: async () => sourceTables(await callAction<ExplainOut>("data_explain_sql", { sql })),
    enabled: open,
    staleTime: Number.POSITIVE_INFINITY,
  });
  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenuTrigger asChild>
        <Button size="sm" variant="ghost">
          <ChartColumn /> Profile
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuLabel>Profile a table this query reads</DropdownMenuLabel>
        {tables.isPending ? (
          <DropdownMenuItem disabled>Finding the tables.</DropdownMenuItem>
        ) : tables.error || !tables.data?.length ? (
          <DropdownMenuItem disabled>No workspace tables found in this query.</DropdownMenuItem>
        ) : (
          tables.data.map((t) => (
            <DropdownMenuItem key={t} onSelect={() => onProfile(t)}>
              {t}
            </DropdownMenuItem>
          ))
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

const toSorting = (sort: SortKey[]): SortingState =>
  sort.map((s) => ({ id: String(s.column), desc: s.desc }));
const fromSorting = (sorting: SortingState): SortKey[] =>
  sorting.map((s) => ({ column: Number(s.id), desc: s.desc }));

export function ResultsPane({
  onCancel,
  onRerun,
  onExport,
  onProfile,
}: {
  onCancel: () => void;
  onRerun: (sort: SortKey[], filters: Filter[]) => void;
  onExport: () => void;
  onProfile: (table: string) => void;
}) {
  const active = useWorkbench((s) => s.active);
  const run = useWorkbench((s) => runFor(s.runs, s.active));
  const updateRun = useWorkbench((s) => s.updateRun);
  const result = run.result;
  const done = result.status === "done" ? result : null;
  const pages = useResultPages(done?.resultId ?? null, done?.total ?? 0);
  const wrappable = run.baseSql ? canWrap(run.baseSql) : false;
  const columns = useMemo(() => done?.columns ?? [], [done?.columns]);
  const hiddenCount = Object.values(run.hidden).filter((v) => v === false).length;

  const setHidden = (hidden: ColumnVisibilityState) => {
    if (active) updateRun(active, { hidden });
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-surface">
      <div
        className="flex h-8 shrink-0 items-center gap-2 border-line border-b bg-raised px-2 text-sm"
        aria-live="polite"
        data-testid="result-status"
      >
        {result.status === "idle" ? (
          <span className="text-muted">Run a query to see rows here.</span>
        ) : result.status === "running" ? (
          <>
            <span className="size-1.5 animate-pulse rounded-full bg-accent" aria-hidden />
            <span>
              Running <Elapsed startedAt={result.startedAt} />
            </span>
            <Button size="sm" onClick={onCancel} className="ml-1">
              <Square /> Cancel
            </Button>
          </>
        ) : result.status === "cancelled" ? (
          <span className="text-warning">
            Cancelled after <span className="tabular">{formatDuration(result.elapsed)}</span>
          </span>
        ) : result.status === "error" ? (
          <span className="truncate text-danger">
            <span className="font-medium">{result.code}</span>
          </span>
        ) : (
          <span>
            <span className="tabular font-medium">{formatCount(result.total)}</span>{" "}
            {result.total === 1 ? "row" : "rows"}{" "}
            <span className="text-muted">
              in <span className="tabular">{formatDuration(result.elapsed)}</span>
            </span>
            {run.sort.length > 0 ? <span className="text-muted">, sorted</span> : null}
            {run.filters.length > 0 ? <span className="text-muted">, filtered</span> : null}
          </span>
        )}
        {done ? (
          <div className="ml-auto flex items-center gap-0.5">
            {run.baseSql ? <ProfileMenu sql={run.baseSql} onProfile={onProfile} /> : null}
            <AddFilter
              columns={columns}
              disabled={!wrappable}
              onAdd={(f) => onRerun(run.sort, [...run.filters, f])}
            />
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button size="sm" variant="ghost">
                  <Columns3 /> Columns
                  {hiddenCount ? (
                    <span className="tabular text-faint">{hiddenCount} hidden</span>
                  ) : null}
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuLabel>Show columns</DropdownMenuLabel>
                {columns.map((c, i) => (
                  <DropdownMenuCheckboxItem
                    // biome-ignore lint/suspicious/noArrayIndexKey: names can repeat; position can't
                    key={i}
                    checked={run.hidden[String(i)] !== false}
                    onSelect={(e) => e.preventDefault()}
                    onCheckedChange={(checked) =>
                      setHidden({ ...run.hidden, [String(i)]: checked })
                    }
                  >
                    {c.name}
                  </DropdownMenuCheckboxItem>
                ))}
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={() => setHidden({})}>Show all</DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            <Button size="sm" variant="ghost" onClick={onExport}>
              <Download /> Export
            </Button>
          </div>
        ) : null}
      </div>
      <FilterChips
        filters={run.filters}
        onRemove={(i) =>
          onRerun(
            run.sort,
            run.filters.filter((_, j) => j !== i),
          )
        }
      />
      <div className="relative min-h-0 flex-1">
        {result.status === "error" ? (
          <div className="p-3" role="alert">
            <p className="max-w-[80ch] whitespace-pre-wrap text-danger text-sm">{result.message}</p>
            <p className="mt-1 text-faint text-xs">Error code: {result.code}</p>
          </div>
        ) : done ? (
          <>
            <DataGrid
              label="Query result"
              columns={columns}
              rowCount={done.total}
              getCell={pages.getCell}
              version={pages.version}
              onRangeChange={pages.onRangeChange}
              sorting={toSorting(run.sort)}
              onSortingChange={wrappable ? (s) => onRerun(fromSorting(s), run.filters) : undefined}
              columnVisibility={run.hidden}
              onColumnVisibilityChange={setHidden}
              empty="The query returned no rows."
            />
            <span className="sr-only" data-testid="pages-in-memory">
              {pages.pagesInMemory}
            </span>
            {pages.error ? (
              <p
                role="alert"
                className="absolute right-2 bottom-2 rounded-sm bg-danger-soft px-2 py-1 text-danger text-xs"
              >
                {pages.error.message}
              </p>
            ) : null}
          </>
        ) : null}
      </div>
    </div>
  );
}
