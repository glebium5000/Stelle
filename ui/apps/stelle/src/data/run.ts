import { ApiError, callAction } from "../api/client";
import type { Column, GetPageOut, JobOut, QueryOut } from "../api/types";

export type RunDone = {
  resultId: string;
  total: number;
  columns: Column[];
  elapsed: number;
};

export type RunCancelled = { cancelled: true; elapsed: number };

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Run a query as a job and wait for it, polling its status. `onJob` gets the job id as
 * soon as there is one, so the caller can cancel it. Failures throw `ApiError`.
 */
export async function runQuery(
  sql: string,
  onJob: (jobId: string) => void,
  pollMs = 200,
): Promise<RunDone | RunCancelled> {
  const first = await callAction<QueryOut>("data_query", { sql, limit: 0, wait_seconds: 0.3 });
  onJob(first.job_id);
  let status: JobOut["status"] = first.status;
  let resultId = first.result_id;
  let total = first.total_rows;
  let elapsed = first.elapsed_seconds;
  while (status === "running" || status === "queued") {
    await sleep(pollMs);
    const job = await callAction<JobOut>("data_job_status", { job_id: first.job_id });
    status = job.status;
    elapsed = job.elapsed_seconds;
    resultId = job.result_id;
    total = job.total_rows;
    if (job.status === "failed") {
      throw new ApiError(
        job.error?.code ?? "query_failed",
        job.error?.message ?? "The query failed.",
        400,
      );
    }
  }
  if (status === "cancelled") return { cancelled: true, elapsed };
  if (!resultId) throw new ApiError("query_failed", "The query finished without a result.", 500);
  // Column names and DuckDB types come from the JSON page; rows come later as Arrow.
  const head = await callAction<GetPageOut>("data_get_page", {
    result_id: resultId,
    offset: 0,
    limit: 1,
  });
  return { resultId, total: total ?? head.total_rows, columns: head.page.columns, elapsed };
}

export async function cancelJob(jobId: string): Promise<void> {
  await callAction<JobOut>("data_cancel_job", { job_id: jobId });
}
