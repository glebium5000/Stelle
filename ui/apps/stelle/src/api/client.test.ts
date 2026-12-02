import { afterEach, expect, test, vi } from "vitest";
import { ApiError, callAction, getBytes } from "./client";

function mockFetch(response: Response | Error) {
  const fn = vi.fn(async () => {
    if (response instanceof Error) throw response;
    return response;
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

afterEach(() => vi.unstubAllGlobals());

test("an action's output comes back as is", async () => {
  const fetchMock = mockFetch(
    Response.json({ status: "ok", action: "data_query", output: { total_rows: 3 } }),
  );
  await expect(callAction("data_query", { sql: "SELECT 1" })).resolves.toEqual({ total_rows: 3 });
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/actions/data_query",
    expect.objectContaining({ method: "POST", body: '{"sql":"SELECT 1"}' }),
  );
});

test("server errors keep their code and message", async () => {
  mockFetch(
    Response.json(
      { code: "query_failed", message: "The query failed: syntax error. Fix the SQL." },
      { status: 400 },
    ),
  );
  const error = await callAction("data_query", { sql: "SELEC" }).catch((e: unknown) => e);
  expect(error).toBeInstanceOf(ApiError);
  expect(error).toMatchObject({ code: "query_failed", status: 400 });
  expect((error as ApiError).message).toContain("syntax error");
});

test("a pending result is an error for the UI", async () => {
  mockFetch(Response.json({ status: "pending", approval_id: "ap_1", summary: "x" }));
  await expect(callAction("data_import_file", {})).rejects.toMatchObject({
    code: "approval_required",
  });
});

test("a server that's gone says what to do", async () => {
  mockFetch(new TypeError("Failed to fetch"));
  await expect(callAction("data_list_sources")).rejects.toMatchObject({
    code: "server_unreachable",
  });
});

test("an answer that isn't JSON still gives a readable error", async () => {
  mockFetch(new Response("<html>", { status: 502 }));
  await expect(getBytes("/api/x")).rejects.toMatchObject({ code: "http_error", status: 502 });
});
