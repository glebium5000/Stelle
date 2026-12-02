import type { ColumnVisibilityState } from "@stelle/ui";
import { create } from "zustand";
import type { Column, EditorTab } from "../api/types";
import type { Filter, SortKey } from "./sql";

export type ResultState =
  | { status: "idle" }
  | { status: "running"; startedAt: number; jobId: string | null }
  | {
      status: "done";
      resultId: string;
      total: number;
      columns: Column[];
      elapsed: number;
      /** The SQL that produced this result, after sort and filter wrapping. */
      ranSql: string;
    }
  | { status: "cancelled"; elapsed: number }
  | { status: "error"; code: string; message: string };

export type TabRun = {
  result: ResultState;
  /** The statement as written in the editor, before sort and filter wrapping. */
  baseSql: string | null;
  span: { from: number; to: number } | null;
  sort: SortKey[];
  filters: Filter[];
  hidden: ColumnVisibilityState;
};

const emptyRun = (): TabRun => ({
  result: { status: "idle" },
  baseSql: null,
  span: null,
  sort: [],
  filters: [],
  hidden: {},
});

type Workbench = {
  tabs: EditorTab[];
  active: string | null;
  runs: Record<string, TabRun>;
  loaded: boolean;
  load: (tabs: EditorTab[], active: string | null) => void;
  newTab: (sql?: string, title?: string) => string;
  closeTab: (id: string) => void;
  setActive: (id: string) => void;
  setSql: (id: string, sql: string) => void;
  renameTab: (id: string, title: string) => void;
  updateRun: (id: string, change: Partial<TabRun>) => void;
};

let counter = 0;
const newId = () => `t${Date.now().toString(36)}${(counter++).toString(36)}`;

function nextTitle(tabs: EditorTab[]): string {
  const used = new Set(tabs.map((t) => t.title));
  for (let n = 1; ; n++) {
    const title = `Query ${n}`;
    if (!used.has(title)) return title;
  }
}

export const useWorkbench = create<Workbench>()((set, get) => ({
  tabs: [],
  active: null,
  runs: {},
  loaded: false,
  load(tabs, active) {
    const list = tabs.length > 0 ? tabs : [{ id: newId(), title: "Query 1", sql: "" }];
    const activeId = list.some((t) => t.id === active) ? active : (list[0]?.id ?? null);
    set({ tabs: list, active: activeId, loaded: true });
  },
  newTab(sql = "", title) {
    const id = newId();
    set((s) => ({
      tabs: [...s.tabs, { id, title: title ?? nextTitle(s.tabs), sql }],
      active: id,
    }));
    return id;
  },
  closeTab(id) {
    const { tabs, active, runs } = get();
    const index = tabs.findIndex((t) => t.id === id);
    if (index === -1) return;
    const rest = tabs.filter((t) => t.id !== id);
    const { [id]: _closed, ...keptRuns } = runs;
    if (rest.length === 0) {
      const fresh = { id: newId(), title: "Query 1", sql: "" };
      set({ tabs: [fresh], active: fresh.id, runs: keptRuns });
      return;
    }
    const nextActive =
      active === id ? (rest[Math.min(index, rest.length - 1)]?.id ?? null) : active;
    set({ tabs: rest, active: nextActive, runs: keptRuns });
  },
  setActive(id) {
    set({ active: id });
  },
  setSql(id, sql) {
    set((s) => ({ tabs: s.tabs.map((t) => (t.id === id ? { ...t, sql } : t)) }));
  },
  renameTab(id, title) {
    set((s) => ({ tabs: s.tabs.map((t) => (t.id === id ? { ...t, title } : t)) }));
  },
  updateRun(id, change) {
    set((s) => ({ runs: { ...s.runs, [id]: { ...(s.runs[id] ?? emptyRun()), ...change } } }));
  },
}));

const EMPTY_RUN: TabRun = Object.freeze(emptyRun());

/** A tab's run, or one shared empty run, so store selectors stay stable. */
export function runFor(runs: Record<string, TabRun>, id: string | null): TabRun {
  return (id ? runs[id] : undefined) ?? EMPTY_RUN;
}
