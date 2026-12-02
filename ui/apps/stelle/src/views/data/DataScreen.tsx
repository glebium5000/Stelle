import {
  type EditorView,
  ResizableGroup,
  ResizableHandle,
  ResizablePanel,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@stelle/ui";
import { useCallback, useMemo, useRef, useState } from "react";
import { sqlToRun } from "../../data/sql";
import { runFor, useWorkbench } from "../../data/store";
import { type AppCommand, useCommands } from "../../shell/commands";
import { AddSourceDialog } from "./AddSourceDialog";
import { CANCEL_SHORTCUT, EditorPane, RUN_SHORTCUT } from "./EditorPane";
import { ExportDialog } from "./ExportDialog";
import { HistoryPanel } from "./HistoryPanel";
import { ResultsPane } from "./ResultsPane";
import { SourcesPanel, tableRef } from "./SourcesPanel";
import { useRunner } from "./useRunner";
import { useCompletionSchema, useSources } from "./useSchema";
import { useTabsPersistence } from "./useTabsPersistence";

type SidePanel = "sources" | "history";

const focus = (selector: string) => () => document.querySelector<HTMLElement>(selector)?.focus();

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
    [runEditor, cancelActive],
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
        <ResizablePanel id="work" minSize="40%">
          <ResizableGroup orientation="vertical" id="data-work">
            <ResizablePanel id="editor" defaultSize="38%" minSize={96}>
              <EditorPane
                schema={schema}
                onRun={runEditor}
                onCancel={cancelActive}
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
                onRerun={(sort, filters) => {
                  if (active && activeRun.baseSql)
                    void run(active, activeRun.baseSql, { sort, filters });
                }}
              />
            </ResizablePanel>
          </ResizableGroup>
        </ResizablePanel>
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
