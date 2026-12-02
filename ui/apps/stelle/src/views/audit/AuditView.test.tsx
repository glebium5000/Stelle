import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { AuditEntry, AuditPage, VerifyResult } from "../../api/types";
import { renderWithClient } from "../../test-utils";
import { AUDIT_PAGE_SIZE, AuditView, auditQuery } from "./AuditView";

function entry(n: number, change: Partial<AuditEntry> = {}): AuditEntry {
  return {
    ts: `2026-12-02T10:${String(n % 60).padStart(2, "0")}:00+00:00`,
    actor: "mcp:claude-code",
    tool: "data_query",
    args: { sql: `SELECT ${n}` },
    action_class: "read",
    approval: "not_required",
    result: { status: "ok", rows: n },
    hashes: {},
    prev_hash: "0".repeat(64),
    hash: n.toString(16).padStart(64, "0"),
    ...change,
  };
}

const all = Array.from({ length: 120 }, (_, i) => entry(120 - i));
all[0] = entry(999, {
  tool: "data_export_result",
  action_class: "write",
  actor: "ui",
  approval: { id: "ap_000000000001", decision: "approved", decided_by: "ui" },
  result: { status: "ok", path: "out/x.csv" },
  hashes: { "out/x.csv": "ab".repeat(32) },
});
let verify: VerifyResult = { ok: true, entries: 120, line: null, reason: null };
let urls: string[] = [];

beforeEach(() => {
  urls = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      urls.push(url);
      if (url === "/api/audit/verify") return Response.json(verify);
      const params = new URL(url, "http://x").searchParams;
      const offset = Number(params.get("offset"));
      const tool = params.get("tool");
      const matching = all.filter((e) => !tool || e.tool === tool);
      const page: AuditPage = {
        total: matching.length,
        offset,
        entries: matching.slice(offset, offset + AUDIT_PAGE_SIZE),
        tools: ["data_export_result", "data_query"],
        actors: ["mcp:claude-code", "ui"],
      };
      return Response.json(page);
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

test("lists entries newest first and pages through them", async () => {
  renderWithClient(<AuditView />);
  const table = await screen.findByRole("table", { name: "Audit entries" });
  const rows = within(table).getAllByRole("row").slice(1);
  expect(rows).toHaveLength(AUDIT_PAGE_SIZE);
  expect(rows[0]?.textContent).toContain("data_export_result");
  expect(screen.getByTestId("audit-range").textContent).toBe("1 to 50 of 120");
  fireEvent.click(screen.getByRole("button", { name: "Older entries" }));
  await vi.waitFor(() =>
    expect(screen.getByTestId("audit-range").textContent).toBe("51 to 100 of 120"),
  );
  expect(urls.at(-1)).toContain("offset=50");
});

test("an entry's details show its arguments, approval, result and file hashes", async () => {
  renderWithClient(<AuditView />);
  const table = await screen.findByRole("table", { name: "Audit entries" });
  fireEvent.click(within(table).getAllByRole("row")[1] as HTMLElement);
  const details = screen.getByTestId("audit-details");
  expect(within(details).getByRole("figure", { name: "Arguments" }).textContent).toContain(
    "SELECT 999",
  );
  expect(within(details).getByRole("figure", { name: "Approval" }).textContent).toContain(
    '"decision": "approved"',
  );
  expect(within(details).getByRole("figure", { name: "Result" }).textContent).toContain(
    "out/x.csv",
  );
  expect(within(details).getByText("ab".repeat(32))).toBeTruthy();
});

test("verify chain reports an intact log", async () => {
  verify = { ok: true, entries: 120, line: null, reason: null };
  renderWithClient(<AuditView />);
  fireEvent.click(screen.getByRole("button", { name: "Verify chain" }));
  expect((await screen.findByTestId("verify-result")).textContent).toBe(
    "Chain intact, 120 entries",
  );
});

test("verify chain names the first broken line and why", async () => {
  verify = { ok: false, entries: 6, line: 7, reason: "the entry was changed after it was written" };
  renderWithClient(<AuditView />);
  fireEvent.click(screen.getByRole("button", { name: "Verify chain" }));
  expect((await screen.findByTestId("verify-result")).textContent).toBe(
    "Line 7 is broken: the entry was changed after it was written.",
  );
});

test("filters become the page's query", () => {
  const query = new URLSearchParams(
    auditQuery({ since: "2026-12-01", until: "2026-12-02", tool: "data_query", actor: "ui" }, 50),
  );
  expect(query.get("offset")).toBe("50");
  expect(query.get("limit")).toBe(String(AUDIT_PAGE_SIZE));
  expect(query.get("tool")).toBe("data_query");
  expect(query.get("actor")).toBe("ui");
  expect(new Date(query.get("since") ?? "").getTime()).toBe(
    new Date("2026-12-01T00:00:00").getTime(),
  );
  expect(new Date(query.get("until") ?? "").getTime()).toBe(
    new Date("2026-12-02T23:59:59.999").getTime(),
  );
  expect(auditQuery({ since: "", until: "", tool: "", actor: "" }, 0)).toBe("offset=0&limit=50");
});
