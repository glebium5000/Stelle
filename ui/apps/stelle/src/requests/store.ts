import { create } from "zustand";
import { emptyRequest, sameRequest } from "./draft";
import type { LiteralSecret, RequestDef, SendOut } from "./types";

/** One open request in the editor. */
export type RequestTab = {
  key: string;
  /** `<collection>/<path>` once saved. Null for a request that has no file yet. */
  path: string | null;
  /** The collection a new request will be saved in, and whose variables it uses. */
  collection: string | null;
  draft: RequestDef;
  /** What the file says, to tell whether there are unsaved changes. Null when unsaved. */
  saved: RequestDef | null;
  writtenOut: LiteralSecret[];
  /** The send in progress, if any. */
  sendingId: string | null;
  result: SendOut | null;
  /** Set when the file can't be read; the tab shows the reason. */
  problem: string | null;
};

export type Layout = "below" | "beside";

type Persisted = {
  paths: string[];
  active: string | null;
  layout: Layout;
  environments: Record<string, string | null>;
};

const STORAGE_KEY = "stelle.api.view";

function load(): Persisted {
  const fallback: Persisted = { paths: [], active: null, layout: "below", environments: {} };
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return fallback;
    const data = JSON.parse(raw) as Partial<Persisted>;
    return {
      paths: Array.isArray(data.paths) ? data.paths.filter((p) => typeof p === "string") : [],
      active: typeof data.active === "string" ? data.active : null,
      layout: data.layout === "beside" ? "beside" : "below",
      environments:
        data.environments && typeof data.environments === "object" ? data.environments : {},
    };
  } catch {
    return fallback;
  }
}

function save(state: RequestState): void {
  const active = state.tabs.find((t) => t.key === state.active)?.path ?? null;
  const data: Persisted = {
    paths: state.tabs.flatMap((t) => (t.path ? [t.path] : [])),
    active,
    layout: state.layout,
    environments: state.environments,
  };
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
  } catch {
    // Private windows can refuse storage. The view works without it.
  }
}

let counter = 0;
function newKey(): string {
  counter += 1;
  return `tab-${Date.now().toString(36)}-${counter}`;
}

export function isDirty(tab: RequestTab): boolean {
  return tab.saved === null || !sameRequest(tab.draft, tab.saved);
}

type RequestState = {
  tabs: RequestTab[];
  active: string | null;
  layout: Layout;
  /** The environment chosen for each collection. */
  environments: Record<string, string | null>;
  /** Paths to reopen, from the last visit. Cleared once the view has opened them. */
  restore: { paths: string[]; active: string | null };

  openSaved: (path: string, draft: RequestDef, writtenOut: LiteralSecret[]) => string;
  openNew: (collection: string | null, draft?: RequestDef) => string;
  update: (key: string, change: (draft: RequestDef) => RequestDef) => void;
  setTab: (key: string, patch: Partial<RequestTab>) => void;
  markSaved: (key: string, path: string, saved: RequestDef, writtenOut: LiteralSecret[]) => void;
  close: (key: string) => void;
  setActive: (key: string) => void;
  setLayout: (layout: Layout) => void;
  setEnvironment: (collection: string, environment: string | null) => void;
  /** After a rename or move, point open tabs at the new path. */
  renamePath: (from: string, to: string, folder: boolean) => void;
  /** After a delete, close tabs for what's gone, unless they have unsaved changes. */
  forgetPath: (path: string, folder: boolean) => void;
  doneRestoring: () => void;
};

const persisted = load();

export const useRequests = create<RequestState>((set, get) => ({
  tabs: [],
  active: null,
  layout: persisted.layout,
  environments: persisted.environments,
  restore: { paths: persisted.paths, active: persisted.active },

  openSaved: (path, draft, writtenOut) => {
    const existing = get().tabs.find((t) => t.path === path);
    if (existing) {
      set({ active: existing.key });
      return existing.key;
    }
    const tab: RequestTab = {
      key: newKey(),
      path,
      collection: path.split("/")[0] ?? null,
      draft,
      saved: draft,
      writtenOut,
      sendingId: null,
      result: null,
      problem: null,
    };
    set((s) => ({ tabs: [...s.tabs, tab], active: tab.key }));
    return tab.key;
  },

  openNew: (collection, draft) => {
    const tab: RequestTab = {
      key: newKey(),
      path: null,
      collection,
      draft: draft ?? emptyRequest(),
      saved: null,
      writtenOut: [],
      sendingId: null,
      result: null,
      problem: null,
    };
    set((s) => ({ tabs: [...s.tabs, tab], active: tab.key }));
    return tab.key;
  },

  update: (key, change) =>
    set((s) => ({
      tabs: s.tabs.map((t) =>
        t.key === key ? { ...t, draft: change(t.draft), problem: null } : t,
      ),
    })),

  setTab: (key, patch) =>
    set((s) => ({ tabs: s.tabs.map((t) => (t.key === key ? { ...t, ...patch } : t)) })),

  markSaved: (key, path, saved, writtenOut) =>
    set((s) => ({
      tabs: s.tabs.map((t) =>
        t.key === key
          ? {
              ...t,
              path,
              collection: path.split("/")[0] ?? t.collection,
              saved,
              draft: saved,
              writtenOut,
            }
          : t,
      ),
    })),

  close: (key) =>
    set((s) => {
      const index = s.tabs.findIndex((t) => t.key === key);
      const tabs = s.tabs.filter((t) => t.key !== key);
      const active =
        s.active === key ? (tabs[Math.min(index, tabs.length - 1)]?.key ?? null) : s.active;
      return { tabs, active };
    }),

  setActive: (key) => set({ active: key }),
  setLayout: (layout) => set({ layout }),
  setEnvironment: (collection, environment) =>
    set((s) => ({ environments: { ...s.environments, [collection]: environment } })),

  renamePath: (from, to, folder) =>
    set((s) => ({
      tabs: s.tabs.map((t) => {
        if (!t.path) return t;
        if (t.path === from) return { ...t, path: to };
        if (folder && t.path.startsWith(`${from}/`))
          return { ...t, path: to + t.path.slice(from.length) };
        return t;
      }),
    })),

  forgetPath: (path, folder) =>
    set((s) => {
      const gone = (t: RequestTab) =>
        t.path !== null && (t.path === path || (folder && t.path.startsWith(`${path}/`)));
      const tabs = s.tabs
        .filter((t) => !gone(t) || isDirty(t))
        .map((t) => (gone(t) ? { ...t, path: null, saved: null } : t));
      const active = tabs.some((t) => t.key === s.active) ? s.active : (tabs.at(-1)?.key ?? null);
      return { tabs, active };
    }),

  doneRestoring: () => set({ restore: { paths: [], active: null } }),
}));

useRequests.subscribe((state) => save(state));
