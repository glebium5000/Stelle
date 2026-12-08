import {
  Button,
  CodeEditor,
  clearMarks,
  cn,
  type EditorView,
  Kbd,
  ListTree,
  markRange,
  Play,
  Plus,
  type SQLNamespace,
  Square,
  TextAlignStart,
  Tooltip,
  X,
} from "@stelle/ui";
import { useEffect, useMemo, useRef, useState } from "react";
import { errorRange } from "../../data/sql";
import { runFor, useWorkbench } from "../../data/store";
import { shortcutKeys } from "../../shell/commands";

export const RUN_SHORTCUT = { mod: true, code: "Enter" } as const;
export const CANCEL_SHORTCUT = { mod: true, code: "Period" } as const;
export const EXPLAIN_SHORTCUT = { mod: true, shift: true, code: "KeyE" } as const;
export const FORMAT_SHORTCUT = { mod: true, shift: true, code: "KeyF" } as const;

function RenameInput({ title, onDone }: { title: string; onDone: (title: string | null) => void }) {
  const [draft, setDraft] = useState(title);
  const finish = () => {
    const next = draft.trim().slice(0, 200);
    onDone(next && next !== title ? next : null);
  };
  return (
    <input
      // biome-ignore lint/a11y/noAutofocus: renaming starts from an explicit double-click
      autoFocus
      aria-label="Tab name"
      value={draft}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={finish}
      onKeyDown={(e) => {
        if (e.key === "Enter") finish();
        if (e.key === "Escape") onDone(null);
      }}
      className="my-1 w-32 rounded-xs border border-accent bg-surface px-1 text-sm outline-none"
    />
  );
}

export function EditorPane({
  schema,
  onRun,
  onCancel,
  onExplain,
  onFormat,
  onViewReady,
}: {
  schema: SQLNamespace;
  onRun: (view: EditorView) => void;
  onCancel: () => void;
  onExplain: (view: EditorView) => void;
  onFormat: (view: EditorView) => void;
  onViewReady: (view: EditorView | null) => void;
}) {
  const tabs = useWorkbench((s) => s.tabs);
  const active = useWorkbench((s) => s.active);
  const runs = useWorkbench((s) => s.runs);
  const { newTab, closeTab, setActive, setSql, renameTab } = useWorkbench.getState();
  const tab = tabs.find((t) => t.id === active);
  const run = runFor(runs, active);
  const running = run.result.status === "running";
  const viewRef = useRef<EditorView | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const tabListRef = useRef<HTMLDivElement | null>(null);
  const onRunRef = useRef(onRun);
  onRunRef.current = onRun;
  const onCancelRef = useRef(onCancel);
  onCancelRef.current = onCancel;
  const onExplainRef = useRef(onExplain);
  onExplainRef.current = onExplain;
  const onFormatRef = useRef(onFormat);
  onFormatRef.current = onFormat;

  const keys = useMemo(
    () => [
      {
        key: "Mod-Enter",
        run: (view: EditorView) => {
          onRunRef.current(view);
          return true;
        },
      },
      {
        key: "Mod-.",
        run: () => {
          onCancelRef.current();
          return true;
        },
      },
      {
        key: "Mod-Shift-e",
        run: (view: EditorView) => {
          onExplainRef.current(view);
          return true;
        },
      },
      {
        key: "Mod-Shift-f",
        run: (view: EditorView) => {
          onFormatRef.current(view);
          return true;
        },
      },
    ],
    [],
  );

  // Point at the bad part of the SQL when an error names it.
  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    if (run.result.status === "error" && run.baseSql && run.span) {
      const range = errorRange(run.result.message, run.baseSql);
      if (range) markRange(view, run.span.from + range.from, run.span.from + range.to);
    } else if (run.result.status === "running") {
      clearMarks(view);
    }
  }, [run.result, run.baseSql, run.span]);

  useEffect(() => {
    const tabsEls = tabListRef.current?.querySelectorAll<HTMLElement>("[data-tab-id]") ?? [];
    const selected = [...tabsEls].find((el) => el.dataset.tabId === active);
    selected?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [active]);

  return (
    <div className="flex h-full min-h-0 flex-col bg-surface">
      <div className="flex h-8 shrink-0 items-stretch border-line border-b bg-raised">
        <div
          ref={tabListRef}
          role="tablist"
          aria-label="Editor tabs"
          // No scrollbar: Windows draws a full one with arrow buttons inside this 32px strip.
          // Tabs past the edge scroll with the wheel, and the active one scrolls into view.
          className="flex min-w-0 items-stretch overflow-x-auto overflow-y-hidden [scrollbar-width:none]"
        >
          {tabs.map((t) => {
            const isActive = t.id === active;
            const state = runFor(runs, t.id).result.status;
            return (
              <div
                key={t.id}
                data-tab-id={t.id}
                className={cn(
                  "group flex shrink-0 items-center gap-1 border-line border-r pr-1 pl-2.5 text-sm",
                  isActive
                    ? "-mb-px border-b border-b-surface bg-surface text-fg"
                    : "text-muted hover:text-fg",
                )}
              >
                {renaming === t.id ? (
                  <RenameInput
                    title={t.title}
                    onDone={(title) => {
                      if (title) renameTab(t.id, title);
                      setRenaming(null);
                    }}
                  />
                ) : (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={isActive}
                    title="Double-click to rename"
                    onClick={() => setActive(t.id)}
                    onDoubleClick={() => setRenaming(t.id)}
                    className="flex h-full items-center gap-1.5 outline-none focus-visible:underline"
                  >
                    {state === "running" ? (
                      <span className="size-1.5 animate-pulse rounded-full bg-accent" aria-hidden />
                    ) : state === "error" ? (
                      <span className="size-1.5 rounded-full bg-danger" aria-hidden />
                    ) : null}
                    <span className="max-w-40 truncate">{t.title}</span>
                    {state === "running" ? <span className="sr-only">, running</span> : null}
                    {state === "error" ? <span className="sr-only">, failed</span> : null}
                  </button>
                )}
                <button
                  type="button"
                  aria-label={`Close ${t.title}`}
                  onClick={() => closeTab(t.id)}
                  className={cn(
                    "inline-flex size-5 items-center justify-center rounded-xs text-faint hover:bg-sunken hover:text-fg",
                    !isActive && "opacity-0 group-hover:opacity-100 focus-visible:opacity-100",
                  )}
                >
                  <X className="size-3" />
                </button>
              </div>
            );
          })}
        </div>
        <Tooltip content="New tab">
          <Button
            variant="ghost"
            size="icon-sm"
            className="my-auto ml-1"
            aria-label="New editor tab"
            onClick={() => newTab()}
          >
            <Plus />
          </Button>
        </Tooltip>
        <div className="ml-auto flex items-center gap-1.5 px-2">
          <Tooltip
            content={`Format the selection, or all the SQL (${shortcutKeys(FORMAT_SHORTCUT).join("+")})`}
          >
            <Button
              size="sm"
              variant="ghost"
              disabled={!tab}
              onClick={() => viewRef.current && onFormat(viewRef.current)}
            >
              <TextAlignStart /> Format
            </Button>
          </Tooltip>
          <Tooltip
            content={`Explain the statement under the cursor (${shortcutKeys(EXPLAIN_SHORTCUT).join("+")})`}
          >
            <Button
              size="sm"
              variant="ghost"
              disabled={!tab}
              onClick={() => viewRef.current && onExplain(viewRef.current)}
            >
              <ListTree /> Explain
            </Button>
          </Tooltip>
          {running ? (
            <Button size="sm" onClick={onCancel}>
              <Square /> Cancel
            </Button>
          ) : null}
          <Button
            size="sm"
            variant="primary"
            disabled={running || !tab}
            onClick={() => viewRef.current && onRun(viewRef.current)}
          >
            <Play /> Run
            <span className="ml-1 flex gap-0.5 opacity-80">
              {shortcutKeys(RUN_SHORTCUT).map((k) => (
                <Kbd key={k} className="border-transparent bg-accent-fg/15 text-accent-fg">
                  {k}
                </Kbd>
              ))}
            </span>
          </Button>
        </div>
      </div>
      <div className="min-h-0 flex-1">
        {tab ? (
          <CodeEditor
            key={tab.id}
            label={`SQL editor, ${tab.title}`}
            value={tab.sql}
            schema={schema}
            keys={keys}
            placeholder="Write SQL here. Run the statement under the cursor, or the selection."
            onChange={(sql) => setSql(tab.id, sql)}
            onReady={(view) => {
              viewRef.current = view;
              onViewReady(view);
            }}
          />
        ) : null}
      </div>
    </div>
  );
}
