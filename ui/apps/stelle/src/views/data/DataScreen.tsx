import {
  type EditorView,
  markRanges,
  ResizableGroup,
  ResizableHandle,
  ResizablePanel,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  toast,
} from "@stelle/ui";
import { useCallback, useMemo, useRef, useState } from "react";
import { ApiError, callAction } from "../../api/client";
import type { ExplainOut, FormatSqlOut } from "../../api/types";
import { editorRange } from "../../data/explain";
import { type ExplainState, explainIsCurrent, useInspector } from "../../data/inspector";
import { sqlToRun } from "../../data/sql";
import { runFor, useWorkbench } from "../../data/store";
import { type AppCommand, useCommands } from "../../shell/commands";
import { AddSourceDialog } from "./AddSourceDialog";
import {
  CANCEL_SHORTCUT,
  EditorPane,
  EXPLAIN_SHORTCUT,
  FORMAT_SHORTCUT,
  RUN_SHORTCUT,
} from "./EditorPane";
import { editorSpanHandlers } from "./ExplainPanel";
import { ExportDialog } from "./ExportDialog";
import { HistoryPanel } from "./HistoryPanel";
import { InspectorPanel } from "./InspectorPanel";
import { ResultsPane } from "./ResultsPane";
import { SourcesPanel, tableRef } from "./SourcesPanel";
import { useRunner } from "./useRunner";
import { allTables, useCompletionSchema, useSources } from "./useSchema";
import { useTabsPersistence } from "./useTabsPersistence";

type SidePanel = "sources" | "history";

const focus = (selector: string) => () => document.querySelector<HTMLElement>(selector)?.focus();

function failure(error: unknown): { code: string; message: string } {
  return error instanceof ApiError
    ? { code: error.code, message: error.message }
    : { code: "internal_error", message: "Something went wrong. Try again." };
}

/** Explain the statement under the cursor, or the selection, and mark its problems. */
export async function explainInEditor(view: EditorView, tabId: string): Promise<ExplainState> {
  const { from, to } = view.state.selection.main;
  const span = sqlToRun(view.state.doc.toString(), from, to);
  if (!span) {
    return {
      status: "error",
      code: "nothing_to_explain",
      message: "There's no statement under the cursor. Write one, or select the SQL to explain.",
    };
  }
  try {
    const out = await callAction<ExplainOut>("data_explain_sql", { sql: span.sql });
    const done: ExplainState = { status: "done", out, tabId, sql: span.sql, base: span.from };
    const problems = [
      ...(out.error ? [{ problem: out.error, className: "cm-error-range" }] : []),
      ...out.warnings.map((problem) => ({ problem, className: "cm-warning-range" })),
    ];
    const ranges = problems.flatMap(({ problem, className }) =>
      problem.start === null || problem.end === null
        ? []
        : [
            {
              ...editorRange(done, problem.start, Math.max(problem.end, problem.start + 1)),
              className,
            },
          ],
    );
    if (view.state.sliceDoc(span.from, span.to) === span.sql) markRanges(view, ranges);
    return done;
  } catch (error) {
    return { status: "error", ...failure(error) };
  }
}

/** Format the selection, or the whole editor. Unchanged SQL with a note leaves the editor alone. */
export async function formatInEditor(view: EditorView): Promise<void> {
  const selection = view.state.selection.main;
  const from = selection.empty ? 0 : selection.from;
  const to = selection.empty ? view.state.doc.length : selection.to;
  const sql = view.state.sliceDoc(from, to);
  if (!sql.trim()) return;
  let out: FormatSqlOut;
  try {
    out = await callAction<FormatSqlOut>("data_format_sql", { sql });
  } catch (error) {
    toast.error(failure(error).message);
    return;
  }
  if (!out.changed) {
    toast(out.note ?? "The SQL is already formatted.");
    return;
  }
  if (view.state.sliceDoc(from, to) !== sql) {
    toast("The SQL changed while it was being formatted. Format it again.");
    return;
  }
  view.dispatch({
    changes: { from, to, insert: out.sql },
    selection: selection.empty ? undefined : { anchor: from, head: from + out.sql.length },
  });
}

export function DataScreen() {
  useTabsPersistence();
  const sources = useSources();
  const schema = useCompletionSchema(sources.data);
  const { run, cancel } = useRunner();
  const [side, setSide] = useState<SidePanel>("sources");
  const [adding, setAdding] = useState(false);
  const [exporting, setExporting] = useState(false);
  const viewRef = useRef<EditorView | null>(null);
  const loaded = useWorkbench((s) => s.loaded);
  const active = useWorkbench((s) => s.active);
  const activeTab = useWorkbench((s) => s.tabs.find((t) => t.id === s.active));
  const activeRun = useWorkbench((s) => runFor(s.runs, s.active));
  const done = activeRun.result.status === "done" ? activeRun.result : null;
  const inspectorOpen = useInspector((s) => s.open);
  const explain = useInspector((s) => s.explain);
  const explainCurrent = explainIsCurrent(explain, active, activeTab?.sql);
  const tables = useMemo(() => allTables(sources.data), [sources.data]);

  const explainEditor = useCallback(async (view: EditorView | null = viewRef.current) => {
    const tabId = useWorkbench.getState().active;
    if (!view || !tabId) return;
    const { showExplain } = useInspector.getState();
    showExplain({ status: "running" });
    showExplain(await explainInEditor(view, tabId));
  }, []);

  const formatEditor = useCallback((view: EditorView | null = viewRef.current) => {
    if (view) void formatInEditor(view);
  }, []);

  const spanHandlers = useMemo(
    () =>
      editorSpanHandlers(
        () => viewRef.current,
        () => useInspector.getState().explain,
      ),
    [],
  );

  const runEditor = useCallback(
    (view: EditorView | null = viewRef.current) => {
      const tabId = useWorkbench.getState().active;
      if (!view || !tabId) return;
      const { from, to } = view.state.selection.main;
      const span = sqlToRun(view.state.doc.toString(), from, to);
      if (!span) return;
      void run(tabId, span.sql, { span: { from: span.from, to: span.to } });
    },
    [run],
  );

  const cancelActive = useCallback(() => {
    const tabId = useWorkbench.getState().active;
    if (tabId) void cancel(tabId);
  }, [cancel]);

  const openInNewTab = useCallback((sql: string, title?: string) => {
    useWorkbench.getState().newTab(sql, title);
  }, []);

  const commands = useMemo<AppCommand[]>(
    () => [
      {
        id: "data.run",
        label: "Run statement or selection",
        group: "Query",
        shortcut: RUN_SHORTCUT,
        run: () => runEditor(),
      },
      {
        id: "data.cancel",
        label: "Cancel running query",
        group: "Query",
        shortcut: CANCEL_SHORTCUT,
        run: cancelActive,
      },
      {
        id: "data.explain",
        label: "Explain statement or selection",
        group: "Query",
        shortcut: EXPLAIN_SHORTCUT,
        run: () => void explainEditor(),
      },
      {
        id: "data.format",
        label: "Format SQL",
        group: "Query",
        shortcut: FORMAT_SHORTCUT,
        run: () => formatEditor(),
      },
      {
        id: "data.profile",
        label: "Show the profile panel",
        group: "Sources",
        shortcut: { alt: true, code: "KeyP" },
        run: () => useInspector.getState().setTab("profile"),
      },
      {
        id: "data.closePanel",
        label: "Close the profile and explain panel",
        group: "Query",
        run: () => useInspector.getState().close(),
      },
      {
        id: "data.newTab",
        label: "New editor tab",
        group: "Query",
        shortcut: { alt: true, code: "KeyT" },
        run: () => useWorkbench.getState().newTab(),
      },
      {
        id: "data.closeTab",
        label: "Close editor tab",
        group: "Query",
        shortcut: { alt: true, code: "KeyW" },
        run: () => {
          const id = useWorkbench.getState().active;
          if (id) useWorkbench.getState().closeTab(id);
        },
      },
      {
        id: "data.export",
        label: "Export result",
        group: "Query",
        shortcut: { alt: true, code: "KeyE" },
        run: () => setExporting(true),
      },
      {
        id: "data.addSource",
        label: "Add source",
        group: "Sources",
        shortcut: { alt: true, code: "KeyA" },
        run: () => setAdding(true),
      },
      {
        id: "data.sources",
        label: "Show sources",
        group: "Sources",
        shortcut: { alt: true, code: "KeyS" },
        run: () => setSide("sources"),
      },
      {
        id: "data.history",
        label: "Show query history",
        group: "Sources",
        shortcut: { alt: true, code: "KeyH" },
        run: () => setSide("history"),
      },
      {
        id: "focus.editor",
        label: "Focus the editor",
        group: "Focus",
        shortcut: { alt: true, code: "Digit1" },
        run: () => viewRef.current?.focus(),
      },
      {
        id: "focus.results",
        label: "Focus the results",
        group: "Focus",
        shortcut: { alt: true, code: "Digit2" },
        run: focus('[role="grid"]'),
      },
      {
        id: "focus.sources",
        label: "Focus the sources",
        group: "Focus",
        shortcut: { alt: true, code: "Digit3" },
        run: () => {
          setSide("sources");
          window.setTimeout(focus('[role="tree"] [tabindex="0"]'), 0);
        },
      },
    ],
    [runEditor, cancelActive, explainEditor, formatEditor],
  );
  useCommands(commands);

  if (!loaded) {
    return <p className="p-4 text-muted text-sm">Opening the workspace.</p>;
  }

  return (
    <>
      <ResizableGroup orientation="horizontal" id="data-main">
        <ResizablePanel id="side" defaultSize="22%" minSize={200} maxSize="45%">
          <Tabs
            value={side}
            onValueChange={(v) => setSide(v as SidePanel)}
            className="flex h-full flex-col bg-raised"
          >
            <TabsList className="shrink-0">
              <TabsTrigger value="sources">Sources</TabsTrigger>
              <TabsTrigger value="history">History</TabsTrigger>
            </TabsList>
            <TabsContent value="sources" className="min-h-0 flex-1">
              <SourcesPanel
                data={sources.data}
                loading={sources.isPending}
                error={sources.error}
                onAdd={() => setAdding(true)}
                onProfileTable={(table) => useInspector.getState().showProfile(table)}
                onQueryTable={(table) =>
                  openInNewTab(
                    `SELECT *\nFROM ${tableRef(table)}\nLIMIT 1000;`,
                    table.split(".").pop(),
                  )
                }
              />
            </TabsContent>
            <TabsContent value="history" className="min-h-0 flex-1">
              <HistoryPanel onOpen={(sql) => openInNewTab(sql)} />
            </TabsContent>
          </Tabs>
        </ResizablePanel>
        <ResizableHandle />
        <ResizablePanel id="work" minSize="30%">
          <ResizableGroup orientation="vertical" id="data-work">
            <ResizablePanel id="editor" defaultSize="38%" minSize={96}>
              <EditorPane
                schema={schema}
                onRun={runEditor}
                onCancel={cancelActive}
                onExplain={explainEditor}
                onFormat={formatEditor}
                onViewReady={(view) => {
                  viewRef.current = view;
                }}
              />
            </ResizablePanel>
            <ResizableHandle />
            <ResizablePanel id="results" minSize={120}>
              <ResultsPane
                onCancel={cancelActive}
                onExport={() => setExporting(true)}
                onProfile={(table) => useInspector.getState().showProfile(table)}
                onRerun={(sort, filters) => {
                  if (active && activeRun.baseSql)
                    void run(active, activeRun.baseSql, { sort, filters });
                }}
              />
            </ResizablePanel>
          </ResizableGroup>
        </ResizablePanel>
        {inspectorOpen ? (
          <>
            <ResizableHandle />
            <ResizablePanel id="inspector" defaultSize="28%" minSize={280} maxSize="50%">
              <InspectorPanel
                tables={tables}
                explainCurrent={explainCurrent}
                onExplain={() => void explainEditor()}
                handlers={spanHandlers}
              />
            </ResizablePanel>
          </>
        ) : null}
      </ResizableGroup>
      <AddSourceDialog open={adding} onOpenChange={setAdding} />
      {done ? (
        <ExportDialog
          open={exporting}
          onOpenChange={setExporting}
          resultId={done.resultId}
          total={done.total}
          title={activeTab?.title ?? "result"}
        />
      ) : null}
    </>
  );
}
