/**
 * The page's side of an open notebook.
 *
 * The server holds the open copy: the notebook's text with edits that aren't saved
 * yet. This class keeps the page in step with it. Typing is kept here as a draft and
 * sent a moment later, so the editor never waits for the server. Everything else
 * (adding, deleting, running, saving) sends any drafts first, so the server always
 * acts on what you see.
 */

import { ApiError } from "../api/client";
import type { EditOp, NotebookCell, NotebookView } from "../api/types";
import * as api from "./api";

export const TYPING_DELAY_MS = 400;
export const POLL_IDLE_MS = 1500;
export const POLL_RUNNING_MS = 300;

export type SessionState = {
  view: NotebookView | null;
  /** Why the notebook couldn't be read. */
  error: ApiError | null;
  /** Text typed into a cell that the server may not have yet, by cell key. */
  drafts: ReadonlyMap<string, string>;
  /** True from the moment a run is asked for until the server shows it running. */
  starting: boolean;
};

type Api = Pick<
  typeof api,
  | "readNotebook"
  | "editNotebook"
  | "saveNotebook"
  | "resolveConflict"
  | "discardChanges"
  | "chooseDraft"
  | "cancelRun"
  | "runCells"
  | "closeNotebook"
>;

const asApiError = (error: unknown): ApiError =>
  error instanceof ApiError
    ? error
    : new ApiError("internal_error", "Something went wrong. Try again.", 0);

export class NotebookSession {
  readonly name: string;
  private readonly api: Api;
  private state: SessionState = { view: null, error: null, drafts: new Map(), starting: false };
  private readonly listeners = new Set<() => void>();
  /** Cells whose editor has focus. Their drafts stay until focus leaves. */
  private readonly held = new Set<string>();
  private structural: EditOp[] = [];
  private typing: ReturnType<typeof setTimeout> | null = null;
  private poll: ReturnType<typeof setTimeout> | null = null;
  private chain: Promise<unknown> = Promise.resolve();
  private disposed = false;
  /** Reads started before the last write are stale by the time they land. */
  private writes = 0;

  constructor(name: string, calls: Api = api) {
    this.name = name;
    this.api = calls;
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getState = (): SessionState => this.state;

  private set(change: Partial<SessionState>): void {
    this.state = { ...this.state, ...change };
    for (const listener of this.listeners) listener();
  }

  /** One thing at a time, in the order asked for. */
  private enqueue<T>(work: () => Promise<T>): Promise<T> {
    const next = this.chain.then(work, work);
    this.chain = next.catch(() => {});
    return next;
  }

  start(): void {
    void this.refresh();
  }

  dispose(): void {
    this.disposed = true;
    if (this.typing) clearTimeout(this.typing);
    if (this.poll) clearTimeout(this.poll);
    // Whatever was typed last still gets to the server before the kernel is stopped.
    void this.flush()
      .catch(() => {})
      .finally(() => this.api.closeNotebook(this.name));
  }

  private schedulePoll(): void {
    if (this.disposed) return;
    if (this.poll) clearTimeout(this.poll);
    const busy = this.state.view?.running || this.state.starting;
    this.poll = setTimeout(() => void this.refresh(), busy ? POLL_RUNNING_MS : POLL_IDLE_MS);
  }

  /** Read the notebook again: cell states, outputs, and changes made elsewhere. */
  async refresh(): Promise<void> {
    const writes = this.writes;
    try {
      const view = await this.api.readNotebook(this.name);
      if (this.disposed || writes !== this.writes) return;
      this.set({ view, error: null, starting: this.state.starting && !view.running });
    } catch (error) {
      if (!this.disposed) this.set({ error: asApiError(error) });
    } finally {
      this.schedulePoll();
    }
  }

  /** The text to show for a cell: what was typed, or what the server has. */
  source(cell: NotebookCell): string {
    return this.state.drafts.get(cell.key) ?? cell.source;
  }

  setSource(key: string, source: string): void {
    const drafts = new Map(this.state.drafts);
    drafts.set(key, source);
    this.set({ drafts });
    if (this.typing) clearTimeout(this.typing);
    this.typing = setTimeout(() => void this.flush().catch(() => {}), TYPING_DELAY_MS);
  }

  /** A cell's editor got focus: keep its draft, so the server's copy can't move the cursor. */
  hold(key: string): void {
    this.held.add(key);
  }

  /** Focus left the cell: send what was typed and go back to showing the server's text. */
  async release(key: string): Promise<void> {
    this.held.delete(key);
    await this.flush().catch(() => {});
  }

  /** Add, delete or relabel a cell. Returns the keys of cells it added. */
  async apply(op: EditOp): Promise<string[]> {
    this.structural.push(op);
    return this.flush();
  }

  /** Send drafts and queued edits. Resolves when the server has them. */
  flush(): Promise<string[]> {
    return this.enqueue(async () => {
      if (this.typing) {
        clearTimeout(this.typing);
        this.typing = null;
      }
      const sent = new Map(this.state.drafts);
      const view = this.state.view;
      const typed: EditOp[] = [];
      for (const [cell, source] of sent) {
        const known = view?.cells.find((c) => c.key === cell);
        if (known && known.source !== source) typed.push({ op: "set_source", cell, source });
      }
      const ops = [...typed, ...this.structural];
      this.structural = [];
      if (ops.length === 0) {
        this.settle(sent, view);
        return [];
      }
      this.writes += 1;
      try {
        const out = await this.send(ops);
        this.settle(sent, out.notebook);
        return out.created;
      } catch (error) {
        const failure = asApiError(error);
        // A cell that is gone can't take its draft. Drop it, or every flush would fail.
        if (failure.code === "cell_not_found") this.settle(sent, this.state.view, true);
        throw failure;
      }
    });
  }

  private async send(ops: EditOp[]) {
    try {
      return await this.api.editNotebook(this.name, this.state.view?.version ?? null, ops);
    } catch (error) {
      if (!(error instanceof ApiError) || error.code !== "notebook_changed") throw error;
      // Someone else changed it first. Edits name cells by key, so they still apply.
      const view = await this.api.readNotebook(this.name);
      this.set({ view });
      return this.api.editNotebook(this.name, view.version, ops);
    }
  }

  /** Forget drafts the server now has, unless their editor still has focus. */
  private settle(sent: Map<string, string>, view: NotebookView | null, drop = false): void {
    const drafts = new Map(this.state.drafts);
    for (const [key, source] of sent) {
      const unchanged = drafts.get(key) === source;
      const gone = !view?.cells.some((c) => c.key === key);
      if ((unchanged && !this.held.has(key)) || gone || (drop && unchanged)) drafts.delete(key);
    }
    this.set({ drafts, view: view ?? this.state.view, error: null });
  }

  async run(cell: string | null, scope: api.RunScope): Promise<void> {
    await this.flush();
    this.set({ starting: true });
    try {
      await this.enqueue(() => this.api.runCells(this.name, cell, scope));
    } finally {
      this.writes += 1;
      await this.refresh();
      this.set({ starting: false });
    }
  }

  async cancel(): Promise<void> {
    this.writes += 1;
    const view = await this.enqueue(() => this.api.cancelRun(this.name));
    this.set({ view, starting: false });
  }

  async save(): Promise<void> {
    await this.flush();
    this.writes += 1;
    const view = await this.enqueue(() => this.api.saveNotebook(this.name));
    this.set({ view });
  }

  /** Throw away every unsaved edit, typed or sent, and go back to the file. */
  async discard(): Promise<void> {
    if (this.typing) clearTimeout(this.typing);
    this.writes += 1;
    const view = await this.enqueue(() => this.api.discardChanges(this.name));
    this.set({ view, drafts: new Map() });
  }

  async draft(keep: "restore" | "discard"): Promise<void> {
    if (keep === "restore") await this.flush();
    this.writes += 1;
    const view = await this.enqueue(() => this.api.chooseDraft(this.name, keep));
    this.set({ view });
  }

  async resolve(keep: "mine" | "disk"): Promise<void> {
    if (keep === "mine") await this.flush();
    this.writes += 1;
    const view = await this.enqueue(() => this.api.resolveConflict(this.name, keep));
    // Taking the file as it is on disk throws the drafts away with the other edits.
    this.set({ view, drafts: keep === "disk" ? new Map() : this.state.drafts });
  }
}
