import { Button, cn, DataGrid, formatCount, formatDuration, Input } from "@stelle/ui";
import { type ReactNode, useCallback, useEffect, useState } from "react";
import type { CellOutput, CellRef, CellState, NotebookCell } from "../../api/types";
import { outputPagesUrl } from "../../notebooks/api";
import { useResultPages } from "../data/useResultPages";

export const CELL_ID = /^[A-Za-z_][A-Za-z0-9_]{0,62}$/;

const STATE_LABEL: Record<CellState, string> = {
  fresh: "Fresh",
  stale: "Stale",
  running: "Running",
  error: "Error",
};

const STATE_TEXT: Record<CellState, string> = {
  fresh: "text-success",
  stale: "text-warning",
  running: "text-accent",
  error: "text-danger",
};

const STATE_RULE: Record<CellState, string> = {
  fresh: "bg-success",
  stale: "bg-warning",
  running: "bg-accent",
  error: "bg-danger",
};

const STATE_HELP: Record<CellState, string> = {
  fresh: "The output is from this source and nothing it reads has run since.",
  stale: "The cell, or a cell it reads, has changed or run since this output was made.",
  running: "The cell is running, or waiting for a cell ahead of it.",
  error: "The cell can't run, or its last run failed.",
};

export const scrollToCell = (key: string) => {
  const element = document.getElementById(`cell-${key}`);
  element?.scrollIntoView({ block: "center", behavior: "smooth" });
  element?.focus({ preventScroll: true });
};

/** The cell's state in words, with a dot in the state's colour. */
export function StateMark({ cell }: { cell: NotebookCell }) {
  const state = cell.state;
  if (!state) return null;
  const label = state === "running" && cell.queued ? "Queued" : STATE_LABEL[state];
  return (
    <span
      className={cn("inline-flex items-center gap-1.5 text-xs", STATE_TEXT[state])}
      title={STATE_HELP[state]}
      data-testid="cell-state"
      data-state={state}
    >
      <span
        aria-hidden
        className={cn(
          "size-1.5 rounded-full",
          STATE_RULE[state],
          state === "running" && !cell.queued && "animate-pulse",
        )}
      />
      {label}
    </span>
  );
}

/** A cell's frame: a rule down the left in the state's colour, a header, then the body. */
export function CellFrame({
  cell,
  header,
  children,
  label,
}: {
  cell: NotebookCell;
  header: ReactNode;
  children: ReactNode;
  label: string;
}) {
  return (
    <section
      id={`cell-${cell.key}`}
      tabIndex={-1}
      aria-label={label}
      data-testid={cell.id ? `cell-${cell.id}` : undefined}
      data-kind={cell.kind}
      className="relative border-line border-y bg-surface outline-none focus-visible:outline-2 focus-visible:outline-accent"
    >
      <span
        aria-hidden
        className={cn(
          "absolute inset-y-0 left-0 w-0.5",
          cell.state ? STATE_RULE[cell.state] : "bg-line",
          cell.state === "stale" && "opacity-50",
        )}
      />
      <div className="flex min-h-8 flex-wrap items-center gap-x-3 gap-y-1 border-line border-b bg-raised py-1 pr-2 pl-3">
        {header}
      </div>
      {children}
    </section>
  );
}

/** The id as a small field: Enter or leaving it applies the change, Escape puts it back. */
export function IdField({
  cell,
  onChange,
}: {
  cell: NotebookCell;
  onChange: (id: string | null) => void;
}) {
  const [draft, setDraft] = useState(cell.id ?? "");
  useEffect(() => setDraft(cell.id ?? ""), [cell.id]);
  const valid = draft === "" || CELL_ID.test(draft);
  const commit = () => {
    if (!valid) {
      setDraft(cell.id ?? "");
      return;
    }
    if (draft !== (cell.id ?? "")) onChange(draft || null);
  };
  return (
    <Input
      aria-label="Cell id"
      aria-invalid={!valid}
      title="Other cells read this one by its id. Letters, digits and underscores."
      value={draft}
      placeholder="no id"
      spellCheck={false}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") e.currentTarget.blur();
        if (e.key === "Escape") setDraft(cell.id ?? "");
      }}
      className="h-6 w-44 font-mono text-xs"
    />
  );
}

function RefList({ label, refs }: { label: string; refs: CellRef[] }) {
  if (refs.length === 0) return null;
  return (
    <span className="inline-flex flex-wrap items-center gap-1 text-faint text-xs">
      {label}
      {refs.map((ref) => (
        <button
          key={ref.key}
          type="button"
          onClick={() => scrollToCell(ref.key)}
          className="rounded-xs bg-sunken px-1 font-mono text-muted hover:bg-accent-soft hover:text-accent"
        >
          {ref.label}
        </button>
      ))}
    </span>
  );
}

/** What the cell reads and what reads it. Each name jumps to that cell. */
export function Links({ cell }: { cell: NotebookCell }) {
  if (cell.reads.length === 0 && cell.read_by.length === 0) return null;
  return (
    <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1" data-testid="cell-links">
      <RefList label="reads" refs={cell.reads} />
      <RefList label="read by" refs={cell.read_by} />
    </span>
  );
}

const GRID_ROWS = 10;
const ROW = 24;
const HEAD = 36;

function OutputGrid({
  notebook,
  output,
  label,
}: {
  notebook: string;
  output: CellOutput;
  label: string;
}) {
  const total = output.row_count ?? 0;
  const urlFor = useCallback(
    (offset: number, limit: number) => outputPagesUrl(notebook, output.key, offset, limit),
    [notebook, output.key],
  );
  // The key is the same after a rerun of the same source, so the finish time is part of
  // what names the result: a rerun fetches its rows again.
  const pages = useResultPages(`${output.key}:${output.finished_at}`, total, urlFor);
  // Ten rows at most, and room for the scrollbar when there are more columns than fit.
  const height = HEAD + Math.max(Math.min(total, GRID_ROWS), 1) * ROW + 2;
  return (
    <div style={{ height }} className="border-line border-t">
      <DataGrid
        label={label}
        columns={output.columns ?? []}
        rowCount={total}
        getCell={pages.getCell}
        version={pages.version}
        onRangeChange={pages.onRangeChange}
        empty="No rows."
      />
      {pages.error ? (
        <p role="alert" className="px-3 py-1 text-danger text-xs">
          {pages.error.message}
        </p>
      ) : null}
    </div>
  );
}

/**
 * Under a code cell: its error, what it printed, and its table in the grid. `actions`
 * go at the end of the line that counts the rows: things to do with the result.
 */
export function OutputBlock({
  notebook,
  cell,
  actions,
}: {
  notebook: string;
  cell: NotebookCell;
  actions?: ReactNode;
}) {
  const output = cell.output;
  const hasTable = output?.columns != null && output.row_count != null;
  const dim = cell.state === "stale" || cell.state === "running";
  if (!cell.error && !cell.note && !output) return null;
  return (
    <div data-testid="cell-output">
      {cell.error ? (
        <div role="alert" className="border-line border-t px-3 py-2">
          <p className="max-w-[90ch] whitespace-pre-wrap text-danger text-sm">
            {cell.error.message}
          </p>
          <p className="mt-0.5 text-faint text-xs">Error code: {cell.error.code}</p>
        </div>
      ) : null}
      {cell.note ? (
        <p className="border-line border-t px-3 py-1.5 text-muted text-sm">{cell.note}</p>
      ) : null}
      {output?.text ? (
        <pre
          data-testid="cell-text"
          className={cn(
            "max-h-80 overflow-auto border-line border-t px-3 py-2 font-mono text-sm leading-5",
            dim && "opacity-60",
          )}
        >
          {output.text}
          {output.text_truncated ? "\n… the rest was cut." : ""}
        </pre>
      ) : null}
      {output && hasTable ? (
        <div className={cn(dim && "opacity-60")}>
          <p className="flex items-center gap-2 border-line border-t bg-raised px-3 py-1 text-sm">
            <span>
              <span className="tabular font-medium">{formatCount(output.row_count ?? 0)}</span>{" "}
              {output.row_count === 1 ? "row" : "rows"}{" "}
              <span className="text-muted">
                in <span className="tabular">{formatDuration(output.elapsed_seconds)}</span>
              </span>
            </span>
            {cell.state === "stale" ? (
              <span className="text-warning text-xs">
                From before the last change. Run to refresh.
              </span>
            ) : null}
            {actions ? <span className="-my-0.5 ml-auto flex items-center">{actions}</span> : null}
          </p>
          <OutputGrid
            notebook={notebook}
            output={output}
            label={`Result of ${cell.id ?? "the cell"}`}
          />
        </div>
      ) : null}
    </div>
  );
}

/** The buttons between cells that add one. */
export function AddCell({
  onAdd,
  always = false,
}: {
  onAdd: (kind: "sql" | "python" | "prose") => void;
  always?: boolean;
}) {
  return (
    <div
      className={cn(
        "flex h-6 items-center gap-1 px-3",
        !always && "opacity-0 transition-opacity focus-within:opacity-100 hover:opacity-100",
      )}
    >
      <span className="text-faint text-xs">Add</span>
      <Button size="sm" variant="ghost" onClick={() => onAdd("sql")}>
        SQL
      </Button>
      <Button size="sm" variant="ghost" onClick={() => onAdd("python")}>
        Python
      </Button>
      <Button size="sm" variant="ghost" onClick={() => onAdd("prose")}>
        Text
      </Button>
    </div>
  );
}
