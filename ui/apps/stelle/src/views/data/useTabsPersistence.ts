import { useEffect } from "react";
import { getJson, sendJson } from "../../api/client";
import type { EditorTabs } from "../../api/types";
import { useWorkbench } from "../../data/store";

const SAVE_DELAY_MS = 600;

/** Loads the workspace's editor tabs once, then saves them a moment after each change. */
export function useTabsPersistence(): void {
  const load = useWorkbench((s) => s.load);

  useEffect(() => {
    let cancelled = false;
    getJson<EditorTabs>("/api/workspace/editor-tabs")
      .catch(() => ({ tabs: [], active: null }) satisfies EditorTabs)
      .then((saved) => {
        if (!cancelled) load(saved.tabs, saved.active);
      });
    return () => {
      cancelled = true;
    };
  }, [load]);

  useEffect(() => {
    let timer: number | undefined;
    const unsubscribe = useWorkbench.subscribe((state, previous) => {
      if (!state.loaded) return;
      if (state.tabs === previous.tabs && state.active === previous.active) return;
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        const body: EditorTabs = { tabs: state.tabs, active: state.active };
        sendJson("PUT", "/api/workspace/editor-tabs", body).catch(() => {
          // Losing a save isn't worth interrupting anyone. The next change tries again.
        });
      }, SAVE_DELAY_MS);
    });
    return () => {
      window.clearTimeout(timer);
      unsubscribe();
    };
  }, []);
}
