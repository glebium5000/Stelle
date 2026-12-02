import {
  type ColumnDef,
  type ColumnSizingState,
  type ColumnVisibilityState,
  columnResizingFeature,
  columnSizingFeature,
  columnVisibilityFeature,
  rowSortingFeature,
  type SortingState,
  tableFeatures,
  useTable,
} from "@tanstack/react-table";
import { observeElementOffset, useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDown, ArrowUp } from "lucide-react";
import {
  type KeyboardEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { cn } from "../lib/cn";
import { type CellValue, formatCell, isNegative, isNumericType, shortType } from "../lib/format";
import { scrollScale } from "../lib/scroll-scale";

export type { ColumnVisibilityState, SortingState };

export type GridColumn = { name: string; type: string };

export const ROW_HEIGHT = 24;
const HEADER_HEIGHT = 36;
const GUTTER_MIN = 48;
/** Green-bar paper banded every three lines, so the eye can follow a wide row. */
const BAND = 3;

const features = tableFeatures({
  columnVisibilityFeature,
  columnSizingFeature,
  columnResizingFeature,
  rowSortingFeature,
});
type Features = typeof features;
type Row = Record<string, never>;
const NO_ROWS: Row[] = [];

function defaultWidth(column: GridColumn): number {
  const base = isNumericType(column.type) ? 104 : 160;
  const forName = column.name.length * 7.5 + 36;
  return Math.round(Math.min(Math.max(base, forName), 320));
}

export type DataGridProps = {
  columns: GridColumn[];
  rowCount: number;
  /** The value at a row and column index, or `undefined` while it's loading. */
  getCell: (row: number, column: number) => CellValue | undefined;
  /** Bump when new rows arrive, so visible cells redraw. */
  version?: number;
  /** Called with the first and last row the grid is about to draw. */
  onRangeChange?: (first: number, last: number) => void;
  /** Column ids are their index as a string, so duplicate names still work. */
  sorting?: SortingState;
  onSortingChange?: (sorting: SortingState) => void;
  columnVisibility?: ColumnVisibilityState;
  onColumnVisibilityChange?: (visibility: ColumnVisibilityState) => void;
  label: string;
  className?: string;
  empty?: ReactNode;
};

/**
 * A virtual grid for results of any size. Rows come from `getCell`, so the caller
 * decides what stays in memory. Sorting is manual: the grid reports it and the caller
 * reruns the query. Arrow keys move the active cell, Ctrl+C copies it.
 */
export function DataGrid({
  columns,
  rowCount,
  getCell,
  version = 0,
  onRangeChange,
  sorting = [],
  onSortingChange,
  columnVisibility = {},
  onColumnVisibilityChange,
  label,
  className,
  empty,
}: DataGridProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [viewport, setViewport] = useState({ width: 0, height: 0 });
  const [active, setActive] = useState<{ row: number; col: number } | null>(null);
  const [columnSizing, setColumnSizing] = useState<ColumnSizingState>({});

  const columnDefs = useMemo<ColumnDef<Features, Row>[]>(
    () =>
      columns.map((column, index) => ({
        id: String(index),
        header: column.name,
        // Rows never pass through the table, but sorting needs an accessor to be allowed.
        accessorFn: () => null,
        size: defaultWidth(column),
        minSize: 56,
        maxSize: 900,
        enableSorting: Boolean(onSortingChange),
        sortDescFirst: false,
      })),
    [columns, onSortingChange],
  );

  const table = useTable({
    features,
    columns: columnDefs,
    data: NO_ROWS,
    manualSorting: true,
    enableMultiSort: true,
    columnResizeMode: "onChange",
    state: { sorting, columnVisibility, columnSizing },
    onSortingChange: (updater) => {
      const next = typeof updater === "function" ? updater(sorting) : updater;
      onSortingChange?.(next);
    },
    onColumnVisibilityChange: (updater) => {
      const next = typeof updater === "function" ? updater(columnVisibility) : updater;
      onColumnVisibilityChange?.(next);
    },
    onColumnSizingChange: setColumnSizing,
  });

  const visible = table.getVisibleLeafColumns();
  const gutter = Math.max(GUTTER_MIN, String(rowCount).length * 8 + 16);
  const totalWidth = gutter + visible.reduce((sum, c) => sum + c.getSize(), 0);

  const bodyHeight = Math.max(viewport.height - HEADER_HEIGHT, 0);
  const scale = scrollScale(rowCount * ROW_HEIGHT, bodyHeight);
  const factorRef = useRef(scale.factor);
  factorRef.current = scale.factor;

  const virtualizer = useVirtualizer({
    count: rowCount,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 8,
    observeElementOffset: (instance, cb) =>
      observeElementOffset(instance, (offset, isScrolling) =>
        cb(offset * factorRef.current, isScrolling),
      ),
  });

  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const measure = () => setViewport({ width: el.clientWidth, height: el.clientHeight });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const items = virtualizer.getVirtualItems();
  const offset = virtualizer.scrollOffset ?? 0;
  const first = items[0]?.index ?? 0;
  const last = items[items.length - 1]?.index ?? -1;

  useEffect(() => {
    if (last >= first && rowCount > 0) onRangeChange?.(first, last);
  }, [first, last, rowCount, onRangeChange]);

  // A new result starts at the top.
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset only when the shape changes
  useEffect(() => {
    setActive(null);
    if (scrollRef.current) scrollRef.current.scrollTop = 0;
  }, [columns, rowCount]);

  const scrollToRow = useCallback(
    (row: number) => {
      const el = scrollRef.current;
      if (!el) return;
      const top = row * ROW_HEIGHT;
      const current = el.scrollTop * factorRef.current;
      let target: number | null = null;
      if (top < current) target = top;
      else if (top + ROW_HEIGHT > current + bodyHeight) target = top + ROW_HEIGHT - bodyHeight;
      if (target !== null) el.scrollTop = target / factorRef.current;
    },
    [bodyHeight],
  );

  const scrollToColumn = useCallback(
    (col: number) => {
      const el = scrollRef.current;
      const column = visible[col];
      if (!el || !column) return;
      let left = gutter;
      for (let i = 0; i < col; i++) left += visible[i]?.getSize() ?? 0;
      const right = left + column.getSize();
      if (left - gutter < el.scrollLeft) el.scrollLeft = left - gutter;
      else if (right > el.scrollLeft + el.clientWidth) el.scrollLeft = right - el.clientWidth;
    },
    [visible, gutter],
  );

  const move = (row: number, col: number) => {
    const r = Math.min(Math.max(row, 0), rowCount - 1);
    const c = Math.min(Math.max(col, 0), visible.length - 1);
    if (r < 0 || c < 0) return;
    setActive({ row: r, col: c });
    scrollToRow(r);
    scrollToColumn(c);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (rowCount === 0 || visible.length === 0) return;
    const at = active ?? { row: 0, col: 0 };
    const page = Math.max(Math.floor(bodyHeight / ROW_HEIGHT) - 1, 1);
    const mod = event.ctrlKey || event.metaKey;
    switch (event.key) {
      case "ArrowDown":
        move(mod ? rowCount - 1 : at.row + 1, at.col);
        break;
      case "ArrowUp":
        move(mod ? 0 : at.row - 1, at.col);
        break;
      case "ArrowRight":
        move(at.row, mod ? visible.length - 1 : at.col + 1);
        break;
      case "ArrowLeft":
        move(at.row, mod ? 0 : at.col - 1);
        break;
      case "PageDown":
        move(at.row + page, at.col);
        break;
      case "PageUp":
        move(at.row - page, at.col);
        break;
      case "Home":
        move(mod ? 0 : at.row, 0);
        break;
      case "End":
        move(mod ? rowCount - 1 : at.row, visible.length - 1);
        break;
      case "c":
      case "C": {
        if (!mod || !active) return;
        const column = visible[active.col];
        if (!column) return;
        const text = formatCell(getCell(active.row, Number(column.id))) ?? "";
        void navigator.clipboard?.writeText(text);
        break;
      }
      default:
        return;
    }
    event.preventDefault();
  };

  const activeColumn = active ? visible[active.col] : undefined;
  const activeLabel =
    active && activeColumn
      ? `Row ${active.row + 1}, ${columns[Number(activeColumn.id)]?.name ?? ""}: ${
          formatCell(getCell(active.row, Number(activeColumn.id))) ?? "null"
        }`
      : "";

  return (
    <div
      ref={scrollRef}
      role="grid"
      aria-label={label}
      aria-rowcount={rowCount + 1}
      aria-colcount={visible.length}
      tabIndex={0}
      onKeyDown={onKeyDown}
      data-version={version}
      className={cn(
        "relative h-full w-full overflow-auto bg-surface outline-none focus-visible:outline-2 focus-visible:outline-accent focus-visible:-outline-offset-2",
        className,
      )}
    >
      <div role="rowgroup" className="sticky top-0 z-20 flex" style={{ width: totalWidth }}>
        <div role="row" aria-rowindex={1} className="flex border-line-strong border-b bg-raised">
          <div
            className="sticky left-0 z-10 border-line border-r bg-raised"
            style={{ width: gutter, height: HEADER_HEIGHT }}
            aria-hidden
          />
          {table.getHeaderGroups()[0]?.headers.map((header) => {
            const column = columns[Number(header.column.id)];
            if (!column) return null;
            const sorted = header.column.getIsSorted();
            const numeric = isNumericType(column.type);
            const sortIndex = sorting.length > 1 ? header.column.getSortIndex() + 1 : null;
            return (
              <div
                key={header.id}
                role="columnheader"
                aria-sort={
                  sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : "none"
                }
                className="relative flex flex-col justify-center border-line border-r px-2"
                style={{ width: header.getSize(), height: HEADER_HEIGHT }}
              >
                <button
                  type="button"
                  tabIndex={-1}
                  disabled={!header.column.getCanSort()}
                  onClick={header.column.getToggleSortingHandler()}
                  title={`${column.name}, ${column.type}`}
                  className={cn(
                    "flex w-full min-w-0 items-center gap-1 text-left disabled:cursor-default",
                    numeric && "flex-row-reverse text-right",
                  )}
                >
                  <span className="truncate font-medium text-fg text-sm leading-4">
                    {column.name}
                  </span>
                  {sorted ? (
                    <span className="inline-flex shrink-0 items-center text-accent">
                      {sorted === "asc" ? (
                        <ArrowUp className="size-3" aria-hidden />
                      ) : (
                        <ArrowDown className="size-3" aria-hidden />
                      )}
                      {sortIndex ? <span className="tabular text-2xs">{sortIndex}</span> : null}
                    </span>
                  ) : null}
                </button>
                <span
                  className={cn(
                    "truncate text-2xs text-faint leading-3.5",
                    numeric && "text-right",
                  )}
                >
                  {shortType(column.type)}
                </span>
                <div
                  aria-hidden
                  onMouseDown={header.getResizeHandler()}
                  onTouchStart={header.getResizeHandler()}
                  onDoubleClick={() => header.column.resetSize()}
                  className={cn(
                    "absolute top-0 -right-1 z-10 h-full w-2 cursor-col-resize",
                    header.column.getIsResizing() && "bg-accent/40",
                  )}
                />
              </div>
            );
          })}
        </div>
      </div>

      {rowCount === 0 ? (
        <div className="px-3 py-6 text-muted text-sm">{empty ?? "No rows."}</div>
      ) : (
        <div role="rowgroup" style={{ height: scale.height, width: totalWidth }}>
          <div
            className="sticky overflow-hidden"
            style={{
              top: HEADER_HEIGHT,
              height: Math.min(bodyHeight, scale.height),
              width: totalWidth,
            }}
          >
            {items.map((item) => {
              const row = item.index;
              const banded = Math.floor(row / BAND) % 2 === 1;
              return (
                <div
                  key={item.key}
                  role="row"
                  aria-rowindex={row + 2}
                  className={cn("absolute left-0 flex", banded ? "bg-band" : "bg-surface")}
                  style={{
                    height: ROW_HEIGHT,
                    width: totalWidth,
                    transform: `translateY(${item.start - offset}px)`,
                  }}
                >
                  <div
                    role="rowheader"
                    className={cn(
                      "tabular sticky left-0 z-10 flex items-center justify-end border-line border-r px-2 text-2xs text-faint",
                      banded ? "bg-band" : "bg-surface",
                    )}
                    style={{ width: gutter }}
                  >
                    {row + 1}
                  </div>
                  {visible.map((col, colIndex) => {
                    const index = Number(col.id);
                    const column = columns[index];
                    const value = getCell(row, index);
                    const text = formatCell(value);
                    const numeric = column ? isNumericType(column.type) : false;
                    const isActive = active?.row === row && active.col === colIndex;
                    return (
                      <div
                        key={col.id}
                        role="gridcell"
                        aria-selected={isActive}
                        onMouseDown={() => setActive({ row, col: colIndex })}
                        className={cn(
                          "flex items-center truncate border-line/60 border-r px-2 text-sm",
                          numeric && "tabular justify-end",
                          value === undefined && "text-faint",
                          text === null && value !== undefined && "text-null italic",
                          numeric && isNegative(value) && "text-negative",
                          isActive && "outline-2 outline-accent -outline-offset-2",
                        )}
                        style={{ width: col.getSize() }}
                      >
                        <span className="truncate">
                          {value === undefined ? "·" : (text ?? "null")}
                        </span>
                      </div>
                    );
                  })}
                </div>
              );
            })}
          </div>
        </div>
      )}
      <div className="sr-only" aria-live="polite">
        {activeLabel}
      </div>
    </div>
  );
}
