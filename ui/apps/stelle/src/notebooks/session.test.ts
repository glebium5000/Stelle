import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { ApiError } from "../api/client";
import type { EditOp, NotebookCell, NotebookView } from "../api/types";
import { NotebookSession, TYPING_DELAY_MS } from "./session";

const cell = (key: string, source: string, change: Partial<NotebookCell> = {}): NotebookCell => ({
  key,
  kind: "sql",
  id: key,
  data: null,
  source,
  state: "stale",
  queued: false,
  error: null,
  note: null,
  reads: [],
  read_by: [],
  output: null,
  ...change,
});

const notebook = (cells: NotebookCell[], change: Partial<NotebookView> = {}): NotebookView => ({
  name: "demo",
  path: "notebooks/demo.md",
  version: 1,
  unsaved: false,
  conflict: false,
  sql_schema: "nb_demo",
  kernel: "not_started",
  running: false,
  cells,
  note: null,
  ...change,
});

/** A stand-in server: it holds the notebook and applies edits the way the real one does. */
function fakeServer(initial: NotebookView) {
  let view = initial;
  const calls: { version: number | null; ops: EditOp[] }[] = [];
  const api = {
    readNotebook: vi.fn(async () => view),
    editNotebook: vi.fn(async (_name: string, version: number | null, ops: EditOp[]) => {
      calls.push({ version, ops });
      if (version !== null && version !== view.version) {
        throw new ApiError("notebook_changed", "changed", 409);
      }
      let cells = view.cells;
      const created: string[] = [];
      for (const op of ops) {
        if (op.op === "set_source") {
          if (!cells.some((c) => c.key === op.cell)) {
            throw new ApiError("cell_not_found", "gone", 404);
          }
          cells = cells.map((c) => (c.key === op.cell ? { ...c, source: op.source.trim() } : c));
        } else if (op.op === "insert") {
          const key = `new${cells.length}`;
          cells = [...cells, cell(key, op.source ?? "")];
          created.push(key);
        } else if (op.op === "delete") {
          cells = cells.filter((c) => c.key !== op.cell);
        }
      }
      view = { ...view, cells, version: view.version + 1, unsaved: true };
      return { notebook: view, created };
    }),
    saveNotebook: vi.fn(async () => {
      view = { ...view, unsaved: false };
      return view;
    }),
    resolveConflict: vi.fn(async () => {
      view = { ...view, conflict: false };
      return view;
    }),
    discardChanges: vi.fn(async () => {
      view = { ...view, unsaved: false };
      return view;
    }),
    chooseDraft: vi.fn(async () => {
      view = { ...view, draft: null };
      return view;
    }),
    cancelRun: vi.fn(async () => view),
    runCells: vi.fn(async () => {
      view = { ...view, running: true };
      return {
        status: "running" as const,
        notebook: "demo",
        run_id: "r",
        ran: [],
        cells: [],
        note: null,
      };
    }),
    closeNotebook: vi.fn(),
  };
  return {
    api,
    calls,
    change: (next: Partial<NotebookView>) => {
      view = { ...view, ...next };
    },
    current: () => view,
  };
}

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

async function opened(server: ReturnType<typeof fakeServer>): Promise<NotebookSession> {
  const session = new NotebookSession("demo", server.api);
  await session.refresh();
  return session;
}

test("typing shows at once and reaches the server after a pause, in one call", async () => {
  const server = fakeServer(notebook([cell("a", "select 1")]));
  const session = await opened(server);
  session.setSource("a", "select 12");
  session.setSource("a", "select 123");
  const shown = session.getState().view?.cells[0];
  expect(shown && session.source(shown)).toBe("select 123");
  expect(server.calls).toHaveLength(0);

  await vi.advanceTimersByTimeAsync(TYPING_DELAY_MS + 1);
  expect(server.calls).toEqual([
    { version: 1, ops: [{ op: "set_source", cell: "a", source: "select 123" }] },
  ]);
  expect(session.getState().drafts.size).toBe(0);
  expect(session.getState().view?.version).toBe(2);
  session.dispose();
});

test("a focused cell keeps its draft, so the server's tidied text can't move the cursor", async () => {
  const server = fakeServer(notebook([cell("a", "select 1")]));
  const session = await opened(server);
  session.hold("a");
  session.setSource("a", "select 1\n");
  await session.flush();
  // The server stripped the trailing newline, but the editor still shows what was typed.
  expect(server.current().cells[0]?.source).toBe("select 1");
  expect(session.getState().drafts.get("a")).toBe("select 1\n");

  await session.release("a");
  expect(session.getState().drafts.size).toBe(0);
  session.dispose();
});

test("running sends what was typed first", async () => {
  const server = fakeServer(notebook([cell("a", "select 1")]));
  const session = await opened(server);
  session.setSource("a", "select 2");
  await session.run("a", "cell");
  expect(server.calls[0]?.ops).toEqual([{ op: "set_source", cell: "a", source: "select 2" }]);
  expect(server.api.runCells).toHaveBeenCalledWith("demo", "a", "cell");
  const editOrder = server.api.editNotebook.mock.invocationCallOrder[0] ?? 0;
  const runOrder = server.api.runCells.mock.invocationCallOrder[0] ?? 0;
  expect(editOrder).toBeLessThan(runOrder);
  expect(session.getState().view?.running).toBe(true);
  session.dispose();
});

test("saving sends what was typed first", async () => {
  const server = fakeServer(notebook([cell("a", "select 1")]));
  const session = await opened(server);
  session.setSource("a", "select 2");
  await session.save();
  expect(server.current().cells[0]?.source).toBe("select 2");
  expect(session.getState().view?.unsaved).toBe(false);
  session.dispose();
});

test("adding a cell returns its key", async () => {
  const server = fakeServer(notebook([cell("a", "select 1")]));
  const session = await opened(server);
  const created = await session.apply({ op: "insert", after: "a", kind: "sql", source: "" });
  expect(created).toEqual(["new1"]);
  expect(session.getState().view?.cells).toHaveLength(2);
  session.dispose();
});

test("an edit made against an old version is sent again against the new one", async () => {
  const server = fakeServer(notebook([cell("a", "select 1"), cell("b", "select 2")]));
  const session = await opened(server);
  // Something else changed the notebook: a proposal was approved, or another tab typed.
  server.change({ version: 5 });
  session.setSource("b", "select 22");
  await session.flush();
  expect(server.calls.map((c) => c.version)).toEqual([1, 5]);
  expect(server.current().cells[1]?.source).toBe("select 22");
  session.dispose();
});

test("a draft for a cell that is gone is dropped", async () => {
  const server = fakeServer(notebook([cell("a", "select 1"), cell("b", "select 2")]));
  const session = await opened(server);
  session.setSource("b", "select 22");
  server.change({ cells: [cell("a", "select 1")], version: 2 });
  await session.refresh();
  await expect(session.flush()).resolves.toEqual([]);
  expect(session.getState().drafts.size).toBe(0);
  session.dispose();
});

test("polling is quick while cells run and slow when idle", async () => {
  const server = fakeServer(notebook([cell("a", "select 1")], { running: true }));
  const session = await opened(server);
  const reads = () => server.api.readNotebook.mock.calls.length;
  const before = reads();
  await vi.advanceTimersByTimeAsync(1000);
  expect(reads() - before).toBeGreaterThanOrEqual(3);

  server.change({ running: false });
  await vi.advanceTimersByTimeAsync(400);
  const idle = reads();
  await vi.advanceTimersByTimeAsync(1000);
  expect(reads() - idle).toBeLessThanOrEqual(1);
  session.dispose();
});

test("a read that started before a write doesn't overwrite what the write returned", async () => {
  const server = fakeServer(notebook([cell("a", "select 1")]));
  const session = await opened(server);
  let release: (view: NotebookView) => void = () => {};
  server.api.readNotebook.mockImplementationOnce(
    () => new Promise<NotebookView>((resolve) => (release = resolve)),
  );
  const slowRead = session.refresh();
  session.setSource("a", "select 2");
  await session.flush();
  release(notebook([cell("a", "select 1")]));
  await slowRead;
  expect(session.getState().view?.cells[0]?.source).toBe("select 2");
  session.dispose();
});

test("taking the file from disk throws drafts away", async () => {
  const server = fakeServer(notebook([cell("a", "select 1")], { conflict: true }));
  const session = await opened(server);
  session.hold("a");
  session.setSource("a", "select 2");
  await session.resolve("disk");
  expect(session.getState().drafts.size).toBe(0);
  expect(server.calls).toHaveLength(0);
  session.dispose();
});

test("leaving sends the last typing, then stops the kernel", async () => {
  const server = fakeServer(notebook([cell("a", "select 1")]));
  const session = await opened(server);
  session.setSource("a", "select 2");
  session.dispose();
  await vi.runAllTimersAsync();
  expect(server.current().cells[0]?.source).toBe("select 2");
  expect(server.api.closeNotebook).toHaveBeenCalledWith("demo");
});

test("a notebook that can't be read gives its error and keeps trying", async () => {
  const server = fakeServer(notebook([]));
  server.api.readNotebook.mockRejectedValueOnce(new ApiError("notebook_not_found", "gone", 404));
  const session = await opened(server);
  expect(session.getState().error?.code).toBe("notebook_not_found");
  await vi.advanceTimersByTimeAsync(2000);
  expect(session.getState().error).toBeNull();
  session.dispose();
});
