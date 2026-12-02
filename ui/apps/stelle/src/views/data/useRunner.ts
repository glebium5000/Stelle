import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { ApiError } from "../../api/client";
import { cancelJob, runQuery } from "../../data/run";
import { canWrap, type Filter, type SortKey, wrapQuery } from "../../data/sql";
import { runFor, useWorkbench } from "../../data/store";

export const HISTORY_KEY = ["data", "history"] as const;

/** Tabs whose Cancel was pressed before the server handed back a job id. */
const cancelWhenStarted = new Set<string>();

/** Runs and cancels queries for editor tabs, keeping each tab's result in the store. */
export function useRunner() {
  const queryClient = useQueryClient();

  const run = useCallback(
    async (
      tabId: string,
      sql: string,
      options: {
        span?: { from: number; to: number } | null;
        sort?: SortKey[];
        filters?: Filter[];
      } = {},
    ) => {
      const { updateRun } = useWorkbench.getState();
      const previous = runFor(useWorkbench.getState().runs, tabId);
      if (previous.result.status === "running") return;
      const sort = options.sort ?? [];
      const filters = options.filters ?? [];
      const ranSql = canWrap(sql) ? wrapQuery(sql, sort, filters) : sql;
      const startedAt = performance.now();
      updateRun(tabId, {
        result: { status: "running", startedAt, jobId: null },
        baseSql: sql,
        span: options.span === undefined ? previous.span : options.span,
        sort,
        filters,
      });
      try {
        cancelWhenStarted.delete(tabId);
        const outcome = await runQuery(ranSql, (jobId) => {
          updateRun(tabId, { result: { status: "running", startedAt, jobId } });
          if (cancelWhenStarted.delete(tabId)) void cancelJob(jobId).catch(() => {});
        });
        if ("cancelled" in outcome) {
          updateRun(tabId, { result: { status: "cancelled", elapsed: outcome.elapsed } });
        } else {
          updateRun(tabId, {
            result: {
              status: "done",
              resultId: outcome.resultId,
              total: outcome.total,
              columns: outcome.columns,
              elapsed: outcome.elapsed,
              ranSql,
            },
          });
        }
      } catch (error) {
        const e =
          error instanceof ApiError
            ? error
            : new ApiError("internal_error", "Something went wrong running the query.", 0);
        updateRun(tabId, { result: { status: "error", code: e.code, message: e.message } });
      } finally {
        void queryClient.invalidateQueries({ queryKey: HISTORY_KEY });
      }
    },
    [queryClient],
  );

  const cancel = useCallback(async (tabId: string) => {
    const result = runFor(useWorkbench.getState().runs, tabId).result;
    if (result.status !== "running") return;
    if (!result.jobId) {
      cancelWhenStarted.add(tabId);
      return;
    }
    try {
      await cancelJob(result.jobId);
    } catch {
      // The job may have finished in the meantime. The poll reports what happened.
    }
  }, []);

  return { run, cancel };
}
