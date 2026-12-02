import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Approval } from "../../api/types";
import { renderWithClient } from "../../test-utils";
import { ApprovalsView } from "./ApprovalsView";
import { APPROVALS_POLL_MS, newlyPending, sortApprovals } from "./useApprovals";

function approval(id: string, change: Partial<Approval> = {}): Approval {
  return {
    id,
    action: "data_create_table",
    action_class: "write",
    args: { name: "big_spenders", sql: "SELECT 1", password: "[redacted]" },
    summary: `Create table for ${id}`,
    actor: "mcp:claude-code",
    created_at: "2026-12-02T10:00:00Z",
    status: "pending",
    decided_by: null,
    decided_at: null,
    result: null,
    error: null,
    args_held_in_memory: false,
    ...change,
  };
}

let approvals: Approval[] = [];
let allowed: string[] = [];
let requests: { method: string; url: string; body: unknown }[] = [];

beforeEach(() => {
  approvals = [];
  allowed = [];
  requests = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const method = init.method ?? "GET";
      requests.push({ method, url, body: init.body ? JSON.parse(String(init.body)) : null });
      const decided = /^\/api\/approvals\/(ap_\w+)\/(approve|reject)$/.exec(url);
      if (decided) {
        const [, id, what] = decided;
        approvals = approvals.map((a) =>
          a.id !== id
            ? a
            : {
                ...a,
                status: what === "approve" ? "approved" : "rejected",
                decided_by: "ui",
                decided_at: "2026-12-02T10:05:00Z",
                result: what === "approve" ? { name: "big_spenders", row_count: 246 } : null,
              },
        );
        return Response.json(approvals.find((a) => a.id === id));
      }
      if (url === "/api/approvals") return Response.json(approvals);
      if (url.startsWith("/api/allowances")) {
        if (method === "POST")
          allowed = [(JSON.parse(String(init.body)) as { action_class: string }).action_class];
        if (method === "DELETE") allowed = [];
        return Response.json({ allowed });
      }
      return Response.json({ code: "not_found", message: "Nothing here." }, { status: 404 });
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

test("a new request shows up within a few seconds", async () => {
  renderWithClient(<ApprovalsView />);
  expect(await screen.findByText(/Nothing has been asked yet/)).toBeTruthy();
  approvals = [approval("ap_000000000001")];
  const started = Date.now();
  expect(
    await screen.findByText("Create table for ap_000000000001", {}, { timeout: 5000 }),
  ).toBeTruthy();
  expect(Date.now() - started).toBeLessThan(APPROVALS_POLL_MS + 1500);
  expect(screen.getByTestId("approvals-waiting").textContent).toBe("1 waiting");
  // The arguments as stored, redacted.
  expect(
    screen.getByRole("figure", { name: "Arguments of ap_000000000001" }).textContent,
  ).toContain('"password": "[redacted]"');
});

test("approving runs the change and shows the result; rejecting runs nothing", async () => {
  approvals = [approval("ap_000000000001"), approval("ap_000000000002")];
  renderWithClient(<ApprovalsView />);
  const first = await screen.findByRole("listitem", { name: "Create table for ap_000000000001" });
  fireEvent.click(within(first).getByRole("button", { name: "Approve" }));
  expect(await within(first).findByText(/Approved by ui/)).toBeTruthy();
  expect(
    within(first).getByRole("figure", { name: "Result of ap_000000000001" }).textContent,
  ).toContain('"row_count": 246');

  const second = screen.getByRole("listitem", { name: "Create table for ap_000000000002" });
  fireEvent.click(within(second).getByRole("button", { name: "Reject" }));
  expect(await within(second).findByText(/Nothing ran/)).toBeTruthy();
  const decisions = requests.filter((r) => r.method === "POST").map((r) => r.url);
  expect(decisions).toEqual([
    "/api/approvals/ap_000000000001/approve",
    "/api/approvals/ap_000000000002/reject",
  ]);
});

test("an approval that failed shows the error", async () => {
  approvals = [
    approval("ap_000000000003", {
      status: "approved",
      decided_by: "ui",
      decided_at: "2026-12-02T10:05:00Z",
      error: { code: "source_exists", message: "There's already a source called big_spenders." },
    }),
  ];
  renderWithClient(<ApprovalsView />);
  expect(await screen.findByText("There's already a source called big_spenders.")).toBeTruthy();
  expect(screen.getByText("Error code: source_exists")).toBeTruthy();
});

test("write and network can be allowed for the session, destructive can't", async () => {
  renderWithClient(<ApprovalsView />);
  const write = await screen.findByRole("switch", { name: "Write" });
  expect(screen.getByRole("switch", { name: "Network" })).toBeTruthy();
  expect(screen.queryByRole("switch", { name: /Destructive/ })).toBeNull();
  expect(screen.getByText(/until the Stelle server stops/)).toBeTruthy();
  await vi.waitFor(() => expect(write.hasAttribute("disabled")).toBe(false));
  fireEvent.click(write);
  await vi.waitFor(() => expect(write.getAttribute("aria-checked")).toBe("true"));
  expect(requests.find((r) => r.method === "POST")).toEqual({
    method: "POST",
    url: "/api/allowances",
    body: { action_class: "write" },
  });
  fireEvent.click(write);
  await vi.waitFor(() => expect(write.getAttribute("aria-checked")).toBe("false"));
  expect(
    requests.some((r) => r.method === "DELETE" && r.url === "/api/allowances?action_class=write"),
  ).toBe(true);
});

test("pending requests come first, newest at the top, then decided ones", () => {
  const list = sortApprovals([
    approval("ap_a", { status: "approved", decided_at: "2026-12-02T09:00:00Z" }),
    approval("ap_b", { created_at: "2026-12-02T08:00:00Z" }),
    approval("ap_c", { created_at: "2026-12-02T11:00:00Z" }),
    approval("ap_d", { status: "rejected", decided_at: "2026-12-02T12:00:00Z" }),
  ]);
  expect(list.map((a) => a.id)).toEqual(["ap_c", "ap_b", "ap_d", "ap_a"]);
});

test("only new pending requests count as new", () => {
  const seen = new Set(["ap_a"]);
  const next = [approval("ap_a"), approval("ap_b"), approval("ap_c", { status: "approved" })];
  expect(newlyPending(seen, next).map((a) => a.id)).toEqual(["ap_b"]);
});
