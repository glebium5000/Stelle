import { create } from "zustand";
import type { ExplainOut } from "../api/types";

export type ExplainState =
  | { status: "idle" }
  | { status: "running" }
  | {
      status: "done";
      out: ExplainOut;
      /** The tab and the statement that was explained, and where it starts in the editor. */
      tabId: string;
      sql: string;
      base: number;
    }
  | { status: "error"; code: string; message: string };

export type InspectorTab = "profile" | "explain";

type Inspector = {
  open: boolean;
  tab: InspectorTab;
  /** The table the profile panel shows. */
  table: string | null;
  /** Bumped by Refresh, so the profile is computed again. */
  refreshes: number;
  explain: ExplainState;
  showProfile: (table: string) => void;
  refreshProfile: () => void;
  showExplain: (explain: ExplainState) => void;
  setTab: (tab: InspectorTab) => void;
  close: () => void;
};

/** The panel beside the editor and results: a table's profile, or a statement's breakdown. */
export const useInspector = create<Inspector>()((set) => ({
  open: false,
  tab: "profile",
  table: null,
  refreshes: 0,
  explain: { status: "idle" },
  showProfile: (table) => set({ open: true, tab: "profile", table }),
  refreshProfile: () => set((s) => ({ refreshes: s.refreshes + 1 })),
  showExplain: (explain) => set({ open: true, tab: "explain", explain }),
  setTab: (tab) => set({ open: true, tab }),
  close: () => set({ open: false }),
}));

/** Whether the explained statement is still in the editor, unchanged, where it was. */
export function explainIsCurrent(
  explain: ExplainState,
  tabId: string | null,
  editorText: string | undefined,
): boolean {
  if (explain.status !== "done" || explain.tabId !== tabId || editorText === undefined) {
    return false;
  }
  return editorText.slice(explain.base, explain.base + explain.sql.length) === explain.sql;
}
