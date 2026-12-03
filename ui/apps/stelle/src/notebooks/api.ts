/** Calls for notebooks: actions where MCP clients have them too, routes for the open copy. */

import { callAction, deleteJson, sendJson } from "../api/client";
import type {
  EditNotebookOut,
  EditOp,
  ListNotebooksOut,
  NotebookInfo,
  NotebookView,
  ProposalDiff,
  RunCellOut,
} from "../api/types";

const BASE = "/api/data/notebooks";
const at = (name: string) => `${BASE}/${encodeURIComponent(name)}`;

export const NOTEBOOKS_KEY = ["notebooks"] as const;

export async function listNotebooks(): Promise<NotebookInfo[]> {
  return (await callAction<ListNotebooksOut>("data_list_notebooks")).notebooks;
}

export function readNotebook(name: string): Promise<NotebookView> {
  return callAction<NotebookView>("data_read_notebook", { notebook: name });
}

export function createNotebook(name: string): Promise<NotebookInfo> {
  return sendJson<NotebookInfo>("POST", BASE, { name });
}

export function renameNotebook(name: string, newName: string): Promise<NotebookInfo> {
  return sendJson<NotebookInfo>("POST", `${at(name)}/rename`, { new_name: newName });
}

export function deleteNotebook(name: string): Promise<{ deleted: string }> {
  return deleteJson<{ deleted: string }>(at(name));
}

export function editNotebook(
  name: string,
  version: number | null,
  ops: EditOp[],
): Promise<EditNotebookOut> {
  return sendJson<EditNotebookOut>("POST", `${at(name)}/edit`, { version, ops });
}

export function saveNotebook(name: string): Promise<NotebookView> {
  return sendJson<NotebookView>("POST", `${at(name)}/save`);
}

export function resolveConflict(name: string, keep: "mine" | "disk"): Promise<NotebookView> {
  return sendJson<NotebookView>("POST", `${at(name)}/resolve`, { keep });
}

/** Throw away unsaved edits and go back to the file. */
export function discardChanges(name: string): Promise<NotebookView> {
  return sendJson<NotebookView>("POST", `${at(name)}/discard`);
}

/** Restore or throw away the edits kept from before the server restarted. */
export function chooseDraft(name: string, keep: "restore" | "discard"): Promise<NotebookView> {
  return sendJson<NotebookView>("POST", `${at(name)}/draft`, { keep });
}

export function cancelRun(name: string): Promise<NotebookView> {
  return sendJson<NotebookView>("POST", `${at(name)}/cancel`);
}

/** Tell the server the notebook left the screen, so it stops the Python kernel. */
export function closeNotebook(name: string): void {
  // keepalive lets the request finish while the page is going away.
  void fetch(`${at(name)}/close`, {
    method: "POST",
    credentials: "same-origin",
    keepalive: true,
  }).catch(() => {});
}

export type RunScope = "cell" | "below" | "all";

/** Start a run and return at once. The notebook's cells show how it goes. */
export function runCells(name: string, cell: string | null, scope: RunScope): Promise<RunCellOut> {
  return callAction<RunCellOut>("data_run_notebook_cell", {
    notebook: name,
    cell,
    scope,
    wait_seconds: 0,
  });
}

export type ProposalArgs = {
  notebook: string;
  cell?: string | null;
  language?: "sql" | "python" | "vega-lite" | "markdown";
  source: string;
  after?: string | null;
  data?: string | null;
};

export function proposalDiff(args: ProposalArgs): Promise<ProposalDiff> {
  return sendJson<ProposalDiff>("POST", `${BASE}/proposal-diff`, args);
}

/** Where a cell's cached rows are read from, a page at a time. */
export function outputPagesUrl(name: string, key: string, offset: number, limit: number): string {
  return `${at(name)}/outputs/${key}/pages?offset=${offset}&limit=${limit}`;
}
