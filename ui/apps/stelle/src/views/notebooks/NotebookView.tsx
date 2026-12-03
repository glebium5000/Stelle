import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Kbd,
  Play,
  Save,
  type SQLNamespace,
  Square,
  type Theme,
  Tooltip,
  toast,
} from "@stelle/ui";
import { useQueryClient } from "@tanstack/react-query";
import { Fragment, useCallback, useMemo, useState } from "react";
import { ApiError } from "../../api/client";
import type { CellKind, NotebookCell, NotebookView as NotebookData } from "../../api/types";
import { NOTEBOOKS_KEY, type RunScope } from "../../notebooks/api";
import { buildSpec, defaultForm, specText } from "../../notebooks/chart-spec";
import type { NotebookSession } from "../../notebooks/session";
import { type AppCommand, shortcutKeys, useCommands } from "../../shell/commands";
import { completionSchema, useSources } from "../data/useSchema";
import { ChartCell } from "./ChartCell";
import { CodeCell } from "./CodeCell";
import { ProseCell } from "./ProseCell";
import { AddCell, scrollToCell } from "./parts";
import { useNotebookSession } from "./useNotebookSession";

export const RUN_ALL_SHORTCUT = { mod: true, shift: true, code: "Enter" } as const;
export const SAVE_SHORTCUT = { mod: true, code: "KeyS" } as const;
export const CANCEL_SHORTCUT = { mod: true, code: "Period" } as const;

const NEW_TEXT = "Write here.";

function report(error: unknown) {
  toast.error(error instanceof ApiError ? error.message : "Something went wrong. Try again.");
}

/** Names for autocomplete: the workspace's tables, plus this notebook's cells and their columns. */
function useCellSchema(cells: NotebookCell[]): SQLNamespace {
  const sources = useSources();
  return useMemo(() => {
    const ns = { ...(completionSchema(sources.data) as Record<string, unknown>) };
    for (const cell of cells) {
      if (cell.kind !== "sql" || !cell.id) continue;
      ns[cell.id] = (cell.output?.columns ?? []).map((c) => ({
        label: c.name,
        detail: c.type.toLowerCase(),
        type: "property",
      }));
    }
    return ns as SQLNamespace;
  }, [sources.data, cells]);
}

function Conflict({ session }: { session: NotebookSession }) {
  return (
    <div
      role="alert"
      className="flex shrink-0 flex-wrap items-center gap-2 border-line border-b bg-warning-soft px-4 py-2 text-sm"
    >
      <p className="mr-auto max-w-[80ch]">
        This notebook's file changed on disk while you had unsaved edits. Which do you want to keep?
      </p>
      <Button size="sm" onClick={() => void session.resolve("mine").catch(report)}>
        Keep my edits
      </Button>
      <Button size="sm" onClick={() => void session.resolve("disk").catch(report)}>
        Load the file
      </Button>
    </div>
  );
}

const WHEN = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

function DraftFound({
  session,
  draft,
}: {
  session: NotebookSession;
  draft: NonNullable<NotebookData["draft"]>;
}) {
  const when = WHEN.format(new Date(draft.written_at));
  return (
    <div
      role="alert"
      className="flex shrink-0 flex-wrap items-center gap-2 border-line border-b bg-warning-soft px-4 py-2 text-sm"
    >
      <p className="mr-auto max-w-[80ch]">
        You had unsaved edits to this notebook from {when} when Stelle stopped.
        {draft.file_changed
          ? " The file has changed since, so restoring them replaces that change once you save."
          : ""}
      </p>
      <Button size="sm" onClick={() => void session.draft("restore").catch(report)}>
        Restore edits
      </Button>
      <Button size="sm" onClick={() => void session.draft("discard").catch(report)}>
        Discard them
      </Button>
    </div>
  );
}

export function NotebookView({ name, theme = "light" }: { name: string; theme?: Theme }) {
  const { session, state } = useNotebookSession(name);
  const queryClient = useQueryClient();
  const [focusKey, setFocusKey] = useState<string | null>(null);
  const view = state.view;
  const [discarding, setDiscarding] = useState(false);
  const cells = useMemo(() => view?.cells ?? [], [view?.cells]);
  const schema = useCellSchema(cells);
  const running = Boolean(view?.running) || state.starting;
  const dataCells = useMemo(
    () => cells.filter((c) => (c.kind === "sql" || c.kind === "python") && c.id),
    [cells],
  );

  const run = useCallback(
    (cell: string | null, scope: RunScope) => {
      void session?.run(cell, scope).catch(report);
    },
    [session],
  );
  const cancel = useCallback(() => void session?.cancel().catch(report), [session]);
  const save = useCallback(() => {
    void session
      ?.save()
      .then(() => {
        toast.success("Saved");
        void queryClient.invalidateQueries({ queryKey: NOTEBOOKS_KEY });
      })
      .catch(report);
  }, [session, queryClient]);

  const add = useCallback(
    async (
      after: string | null,
      kind: CellKind,
      extra: { source?: string; data?: string } = {},
    ) => {
      if (!session) return;
      try {
        const created = await session.apply({
          op: "insert",
          after,
          kind,
          source: extra.source ?? (kind === "prose" ? NEW_TEXT : ""),
          data: extra.data,
        });
        const key = created[0];
        if (key) {
          setFocusKey(key);
          window.setTimeout(() => scrollToCell(key), 50);
        }
      } catch (error) {
        report(error);
      }
    },
    [session],
  );

  const commands = useMemo<AppCommand[]>(
    () => [
      {
        id: "notebook.runAll",
        label: "Run all cells",
        group: "Notebook",
        shortcut: RUN_ALL_SHORTCUT,
        run: () => run(null, "all"),
      },
      {
        id: "notebook.save",
        label: "Save notebook",
        group: "Notebook",
        shortcut: SAVE_SHORTCUT,
        run: save,
      },
      {
        id: "notebook.cancel",
        label: "Cancel running cells",
        group: "Notebook",
        shortcut: CANCEL_SHORTCUT,
        run: cancel,
      },
    ],
    [run, save, cancel],
  );
  useCommands(commands);

  if (!session || !view) {
    return state.error ? (
      <div role="alert" className="p-4">
        <p className="max-w-[72ch] text-danger text-sm">{state.error.message}</p>
        <p className="mt-1 text-faint text-xs">Error code: {state.error.code}</p>
      </div>
    ) : (
      <p className="p-4 text-muted text-sm">Opening {name}.</p>
    );
  }

  const apply = (op: Parameters<NotebookSession["apply"]>[0]) =>
    void session.apply(op).catch(report);
  const last = cells[cells.length - 1]?.key ?? null;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex h-10 shrink-0 items-center gap-2 border-line border-b bg-raised px-4">
        <h1 className="truncate font-semibold text-base">{view.name}</h1>
        {view.unsaved ? (
          <span className="inline-flex items-center gap-1.5 text-warning text-xs" role="status">
            <span aria-hidden className="size-1.5 rounded-full bg-warning" />
            Unsaved changes
          </span>
        ) : (
          <span className="text-faint text-xs">{view.path}</span>
        )}
        {view.kernel !== "not_started" ? (
          <span className="text-faint text-xs">
            Python {view.kernel === "busy" ? "running" : "ready"}
          </span>
        ) : null}
        <div className="ml-auto flex items-center gap-1.5">
          {running ? (
            <Button size="sm" onClick={cancel}>
              <Square /> Cancel
            </Button>
          ) : null}
          {view.unsaved ? (
            <Button size="sm" variant="ghost" onClick={() => setDiscarding(true)}>
              Discard changes
            </Button>
          ) : null}
          <Tooltip content={`Save to ${view.path} (${shortcutKeys(SAVE_SHORTCUT).join("+")})`}>
            <Button size="sm" disabled={!view.unsaved || view.conflict} onClick={save}>
              <Save /> Save
            </Button>
          </Tooltip>
          <Button size="sm" variant="primary" disabled={running} onClick={() => run(null, "all")}>
            <Play /> Run all
            <span className="ml-1 flex gap-0.5 opacity-80">
              {shortcutKeys(RUN_ALL_SHORTCUT).map((k) => (
                <Kbd key={k} className="border-transparent bg-accent-fg/15 text-accent-fg">
                  {k}
                </Kbd>
              ))}
            </span>
          </Button>
        </div>
      </header>
      {view.conflict ? <Conflict session={session} /> : null}
      {view.draft ? <DraftFound session={session} draft={view.draft} /> : null}
      <Dialog open={discarding} onOpenChange={setDiscarding}>
        <DialogContent className="w-[min(28rem,calc(100vw-2rem))]">
          <DialogHeader>
            <DialogTitle>Discard your changes?</DialogTitle>
            <DialogDescription>
              The notebook goes back to {view.path} as it is on disk. Your unsaved edits are lost.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button onClick={() => setDiscarding(false)}>Keep them</Button>
            <Button
              variant="danger"
              onClick={() => {
                setDiscarding(false);
                void session.discard().catch(report);
              }}
            >
              Discard changes
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      {view.note ? (
        <p className="shrink-0 border-line border-b bg-warning-soft px-4 py-1.5 text-sm">
          {view.note}
        </p>
      ) : null}
      {state.error ? (
        <p role="alert" className="shrink-0 border-line border-b px-4 py-1.5 text-danger text-sm">
          {state.error.message}
        </p>
      ) : null}
      <div className="min-h-0 flex-1 overflow-auto bg-canvas pb-24" data-testid="notebook-cells">
        <AddCell onAdd={(kind) => void add(null, kind)} always={cells.length === 0} />
        {cells.length === 0 ? (
          <p className="px-4 py-2 text-muted text-sm">
            This notebook is empty. Add a SQL cell, a Python cell or some text.
          </p>
        ) : null}
        {cells.map((cell) => {
          const source = session.source(cell);
          const common = {
            source,
            onSource: (text: string) => session.setSource(cell.key, text),
            onFocus: () => session.hold(cell.key),
            onBlur: () => void session.release(cell.key),
            onDelete: () => apply({ op: "delete", cell: cell.key }),
          };
          return (
            <Fragment key={cell.key}>
              {cell.kind === "prose" ? (
                <ProseCell cell={cell} startEditing={focusKey === cell.key} {...common} />
              ) : cell.kind === "vega-lite" ? (
                <ChartCell
                  notebook={name}
                  cell={cell}
                  dataCells={dataCells}
                  theme={theme}
                  onId={(id) => apply({ op: "set_id", cell: cell.key, id })}
                  onData={(data) => apply({ op: "set_data", cell: cell.key, data })}
                  onRunData={(target) => run(target.key, "cell")}
                  {...common}
                />
              ) : (
                <CodeCell
                  notebook={name}
                  cell={cell as NotebookCell & { kind: "sql" | "python" }}
                  schema={schema}
                  focus={focusKey === cell.key}
                  onRun={(scope) => run(cell.key, scope)}
                  onCancel={cancel}
                  onId={(id) => apply({ op: "set_id", cell: cell.key, id })}
                  onAddChart={() =>
                    void add(cell.key, "vega-lite", {
                      data: cell.id ?? undefined,
                      source: specText(
                        buildSpec(
                          defaultForm(cell.output?.columns ?? []),
                          cell.output?.columns ?? [],
                        ),
                      ),
                    })
                  }
                  {...common}
                />
              )}
              <AddCell onAdd={(kind) => void add(cell.key, kind)} always={cell.key === last} />
            </Fragment>
          );
        })}
      </div>
    </div>
  );
}
