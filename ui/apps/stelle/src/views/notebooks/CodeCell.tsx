import {
  Button,
  ChartColumn,
  CodeEditor,
  CornerDownRight,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  type EditorView,
  Ellipsis,
  LayoutGrid,
  Play,
  type SQLNamespace,
  Square,
  Tooltip,
  Trash2,
} from "@stelle/ui";
import { useMemo, useRef } from "react";
import type { NotebookCell } from "../../api/types";
import type { RunScope } from "../../notebooks/api";
import { shortcutKeys } from "../../shell/commands";
import { CellFrame, IdField, Links, OutputBlock, StateMark } from "./parts";

export const RUN_CELL_SHORTCUT = { mod: true, code: "Enter" } as const;

const KIND = { sql: "SQL", python: "Python" } as const;
const PLACEHOLDER = {
  sql: "Write one SELECT. Read another cell by its id, like a table.",
  python: 'Python. stelle.cell("id") reads a cell, stelle.sql("...") runs a query.',
} as const;

export type CodeCellProps = {
  notebook: string;
  cell: NotebookCell & { kind: "sql" | "python" };
  source: string;
  schema: SQLNamespace;
  focus: boolean;
  onSource: (source: string) => void;
  onFocus: () => void;
  onBlur: () => void;
  onRun: (scope: RunScope) => void;
  onCancel: () => void;
  onId: (id: string | null) => void;
  onDelete: () => void;
  onAddChart: () => void;
  onOpenGallery: () => void;
};

export function CodeCell({
  notebook,
  cell,
  source,
  schema,
  focus,
  onSource,
  onFocus,
  onBlur,
  onRun,
  onCancel,
  onId,
  onDelete,
  onAddChart,
  onOpenGallery,
}: CodeCellProps) {
  const running = cell.state === "running";
  const onRunRef = useRef(onRun);
  onRunRef.current = onRun;
  const viewRef = useRef<EditorView | null>(null);
  const keys = useMemo(
    () => [
      {
        key: "Mod-Enter",
        run: () => {
          onRunRef.current("cell");
          return true;
        },
      },
    ],
    [],
  );
  const name = cell.id ?? `${KIND[cell.kind]} cell`;
  const hasColumns = cell.output?.columns != null;
  const hasTable = hasColumns && cell.id !== null;

  return (
    <CellFrame
      cell={cell}
      label={`${KIND[cell.kind]} cell ${cell.id ?? ""}`.trim()}
      header={
        <>
          <span className="w-12 font-medium text-muted text-xs">{KIND[cell.kind]}</span>
          <IdField cell={cell} onChange={onId} />
          <StateMark cell={cell} />
          <Links cell={cell} />
          <div className="ml-auto flex items-center gap-1">
            {running ? (
              <Button size="sm" onClick={onCancel}>
                <Square /> Cancel
              </Button>
            ) : (
              <Tooltip content={`Run this cell (${shortcutKeys(RUN_CELL_SHORTCUT).join("+")})`}>
                <Button size="sm" aria-label={`Run ${name}`} onClick={() => onRun("cell")}>
                  <Play /> Run
                </Button>
              </Tooltip>
            )}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button size="icon-sm" variant="ghost" aria-label={`More for ${name}`}>
                  <Ellipsis />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem disabled={running} onSelect={() => onRun("below")}>
                  <CornerDownRight /> Run from here
                </DropdownMenuItem>
                <DropdownMenuItem disabled={!hasTable} onSelect={onAddChart}>
                  <ChartColumn /> Add a chart of this
                </DropdownMenuItem>
                <DropdownMenuItem disabled={!hasTable} onSelect={onOpenGallery}>
                  <LayoutGrid /> Pick a chart from the gallery
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={onDelete}>
                  <Trash2 /> Delete cell
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </>
      }
    >
      {/* biome-ignore lint/a11y/noStaticElementInteractions: focus is only watched here, to know which cell is being typed in */}
      <div onFocus={onFocus}>
        <CodeEditor
          label={`${KIND[cell.kind]} editor, ${name}`}
          language={cell.kind}
          value={source}
          schema={cell.kind === "sql" ? schema : undefined}
          keys={keys}
          autoHeight
          syncValue
          focusOnMount={focus}
          placeholder={PLACEHOLDER[cell.kind]}
          onChange={onSource}
          onBlur={onBlur}
          onReady={(view) => {
            viewRef.current = view;
          }}
        />
      </div>
      <OutputBlock
        notebook={notebook}
        cell={cell}
        actions={
          hasColumns ? (
            <Button
              size="sm"
              variant="ghost"
              disabled={!hasTable}
              title={hasTable ? undefined : "Give the cell an id first, so a chart can read it."}
              aria-label={`Chart gallery for ${name}`}
              onClick={onOpenGallery}
            >
              <LayoutGrid /> Chart gallery
            </Button>
          ) : null
        }
      />
    </CellFrame>
  );
}
