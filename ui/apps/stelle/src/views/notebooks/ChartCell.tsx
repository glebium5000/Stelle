import {
  BookmarkPlus,
  Braces,
  Button,
  type ChartHandle,
  CodeEditor,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  Ellipsis,
  FileImage,
  formatCount,
  LayoutGrid,
  Play,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  type Theme,
  Trash2,
  toast,
  VegaChart,
} from "@stelle/ui";
import { useQuery } from "@tanstack/react-query";
import { useMemo, useRef, useState } from "react";
import type { NotebookCell } from "../../api/types";
import {
  buildSpec,
  defaultForm,
  type ChartForm as Form,
  parseSpec,
  readSpec,
  specText,
} from "../../notebooks/chart-spec";
import { CHART_MAX_ROWS, fetchChartRows } from "../../notebooks/rows";
import { ChartForm } from "./ChartForm";
import { CellFrame, IdField, Links, StateMark } from "./parts";

const NO_DATA = "__none__";

function download(name: string, href: string) {
  const link = document.createElement("a");
  link.href = href;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
}

export type ChartCellProps = {
  notebook: string;
  cell: NotebookCell;
  source: string;
  /** The cells a chart can draw: SQL and Python cells with an id. */
  dataCells: NotebookCell[];
  theme: Theme;
  onSource: (source: string) => void;
  onFocus: () => void;
  onBlur: () => void;
  onId: (id: string | null) => void;
  onData: (data: string | null) => void;
  onRunData: (cell: NotebookCell) => void;
  onDelete: () => void;
  /** Open the chart gallery on the cell this chart draws. */
  onOpenGallery: (cell: NotebookCell) => void;
  onSaveTemplate: () => void;
};

export function ChartCell({
  notebook,
  cell,
  source,
  dataCells,
  theme,
  onSource,
  onFocus,
  onBlur,
  onId,
  onData,
  onRunData,
  onDelete,
  onOpenGallery,
  onSaveTemplate,
}: ChartCellProps) {
  const [showSpec, setShowSpec] = useState(false);
  const chart = useRef<ChartHandle>(null);
  const spec = useMemo(() => parseSpec(source), [source]);
  const dataCell = dataCells.find((c) => c.id?.toLowerCase() === cell.data?.toLowerCase()) ?? null;
  const output = dataCell?.output ?? null;
  const columns = useMemo(() => output?.columns ?? [], [output?.columns]);
  const hasTable = output?.columns != null && output.row_count != null;
  const name = cell.id ?? "chart";

  const rows = useQuery({
    queryKey: ["notebook-chart-rows", notebook, output?.key, output?.finished_at],
    queryFn: ({ signal }) => fetchChartRows(notebook, output?.key ?? "", columns, signal),
    enabled: hasTable,
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: 60_000,
  });

  const form: Form = useMemo(() => readSpec(spec) ?? defaultForm(columns), [spec, columns]);
  const formFits = spec !== null && (readSpec(spec) !== null || Object.keys(spec).length === 0);
  const writeForm = (next: Form) => onSource(specText(buildSpec(next, columns)));

  const exportAs = async (kind: "png" | "svg") => {
    try {
      if (!chart.current) throw new Error("The chart isn't drawn yet.");
      if (kind === "png") {
        download(`${name}.png`, await chart.current.toPngUrl(2));
      } else {
        const svg = await chart.current.toSvg();
        const url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" }));
        download(`${name}.svg`, url);
        window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "The chart couldn't be exported.");
    }
  };

  const drawable = spec !== null && !cell.error && (cell.data === null || rows.data !== undefined);
  const empty = spec !== null && Object.keys(spec).length === 0;

  return (
    <CellFrame
      cell={cell}
      label={`Chart ${cell.id ?? ""}`.trim()}
      header={
        <>
          <span className="w-12 font-medium text-muted text-xs">Chart</span>
          <IdField cell={cell} onChange={onId} />
          <span className="inline-flex items-center gap-1.5 text-faint text-xs">
            of
            <Select
              value={dataCell?.id ?? (cell.data ? cell.data : NO_DATA)}
              onValueChange={(value) => onData(value === NO_DATA ? null : value)}
            >
              <SelectTrigger aria-label="Cell to draw" className="h-6 w-44 font-mono text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={NO_DATA}>No cell</SelectItem>
                {cell.data && !dataCell ? (
                  <SelectItem value={cell.data}>{cell.data}</SelectItem>
                ) : null}
                {dataCells.map((c) => (
                  <SelectItem key={c.key} value={c.id ?? ""}>
                    {c.id}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </span>
          <StateMark cell={cell} />
          <Links cell={{ ...cell, reads: [] }} />
          <div className="ml-auto flex items-center gap-1">
            <Button
              size="sm"
              variant="ghost"
              aria-pressed={showSpec}
              onClick={() => setShowSpec((v) => !v)}
            >
              <Braces /> Spec
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button size="sm" variant="ghost" disabled={!drawable || empty}>
                  <FileImage /> Export
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onSelect={() => void exportAs("png")}>PNG image</DropdownMenuItem>
                <DropdownMenuItem onSelect={() => void exportAs("svg")}>SVG image</DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button size="icon-sm" variant="ghost" aria-label={`More for ${name}`}>
                  <Ellipsis />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem
                  disabled={!dataCell || !hasTable}
                  onSelect={() => dataCell && onOpenGallery(dataCell)}
                >
                  <LayoutGrid /> Pick another chart from the gallery
                </DropdownMenuItem>
                <DropdownMenuItem
                  disabled={!hasTable || empty || spec === null}
                  onSelect={onSaveTemplate}
                >
                  <BookmarkPlus /> Save as template
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={onDelete}>
                  <Trash2 /> Delete chart
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </>
      }
    >
      <div className="border-line border-b bg-raised px-3 py-1.5">
        <ChartForm form={form} columns={columns} onChange={writeForm} />
        {formFits ? null : (
          <p className="mt-1 text-faint text-xs">
            This spec was written by hand. Using the form replaces it.
          </p>
        )}
      </div>
      {showSpec ? (
        // biome-ignore lint/a11y/noStaticElementInteractions: focus is only watched here, to know which cell is being typed in
        <div className="border-line border-b" onFocus={onFocus}>
          <CodeEditor
            label={`Vega-Lite spec, ${name}`}
            language="json"
            value={source}
            autoHeight
            syncValue
            placeholder='A Vega-Lite spec, such as {"mark": "bar", "encoding": {}}'
            onChange={onSource}
            onBlur={onBlur}
          />
        </div>
      ) : null}
      <div className="px-3 py-2" data-testid="chart-area">
        {cell.error ? (
          <div role="alert">
            <p className="max-w-[90ch] text-danger text-sm">{cell.error.message}</p>
            <p className="mt-0.5 text-faint text-xs">Error code: {cell.error.code}</p>
          </div>
        ) : spec === null ? (
          <p role="alert" className="text-danger text-sm">
            The spec isn't a JSON object. Fix it, or pick a chart in the form to write a new one.
          </p>
        ) : cell.data === null && !("data" in spec) ? (
          <p className="text-muted text-sm">Pick the cell this chart draws.</p>
        ) : dataCell && !hasTable ? (
          <p className="flex items-center gap-2 text-muted text-sm">
            {dataCell.output
              ? `${dataCell.id} has no table to draw. End it with a query or a DataFrame.`
              : `${dataCell.id} hasn't run yet.`}
            <Button size="sm" onClick={() => onRunData(dataCell)}>
              <Play /> Run {dataCell.id}
            </Button>
          </p>
        ) : rows.error ? (
          <p role="alert" className="text-danger text-sm">
            {rows.error.message}
          </p>
        ) : empty ? (
          <p className="text-muted text-sm">Pick a chart and its fields in the form.</p>
        ) : drawable ? (
          <>
            <VegaChart
              ref={chart}
              spec={spec}
              rows={cell.data === null ? undefined : rows.data}
              theme={theme}
              label={`Chart ${name}${dataCell ? ` of ${dataCell.id}` : ""}`}
            />
            {output && (output.row_count ?? 0) > CHART_MAX_ROWS ? (
              <p className="mt-1 text-warning text-xs">
                Drawn from the first {formatCount(CHART_MAX_ROWS)} of{" "}
                {formatCount(output.row_count ?? 0)} rows. Aggregate in SQL to chart them all.
              </p>
            ) : null}
          </>
        ) : (
          <p className="text-muted text-sm">Reading the rows.</p>
        )}
      </div>
    </CellFrame>
  );
}
