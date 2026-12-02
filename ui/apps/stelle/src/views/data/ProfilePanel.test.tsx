import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { ProfileOut } from "../../api/types";
import { useInspector } from "../../data/inspector";
import fixture from "../../test-fixtures/profile-transactions.json";
import { renderWithClient } from "../../test-utils";
import { ProfilePanel, show } from "./ProfilePanel";

const done = fixture as ProfileOut;
const running: ProfileOut = {
  status: "running",
  job_id: "job_000000000001",
  from_cache: false,
  profile: null,
  note: null,
};
const tables = [{ name: "transactions", type: "table" as const, row_count: 50000, columns: [] }];

let calls: Record<string, unknown>[] = [];

function serve(...answers: ProfileOut[]) {
  calls = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, init: RequestInit) => {
      calls.push(JSON.parse(String(init.body)));
      const output = answers[Math.min(calls.length - 1, answers.length - 1)];
      return Response.json({ status: "ok", action: "data_profile_table", output });
    }),
  );
}

beforeEach(() => {
  useInspector.setState({ open: true, tab: "profile", table: "transactions", refreshes: 0 });
});
afterEach(() => vi.unstubAllGlobals());

test("shows the burst week as the busiest ts bin and 1,000, 100 and 500 as amount's top values", async () => {
  serve(done);
  renderWithClient(<ProfilePanel tables={tables} />);
  const ts = await screen.findByTestId("profile-column-ts");
  const busiest = within(ts).getByRole("img").querySelector(".fill-accent");
  expect(busiest?.querySelector("title")?.textContent).toMatch(
    /^2026-02-24 18:13:23 to 2026-03-15/,
  );

  const amount = screen.getByTestId("profile-column-amount");
  fireEvent.click(within(amount).getByRole("button", { name: "Top values" }));
  const top = within(amount).getByRole("list", { name: "Top values of amount" });
  const values = within(top)
    .getAllByRole("listitem")
    .map((li) => li.firstElementChild?.nextElementSibling?.textContent);
  expect(values.slice(0, 3)).toEqual(["1,000", "100", "500"]);
  expect(within(amount).getByText(/outside 1.5 times the interquartile range/)).toBeTruthy();
});

test("says when a profile came from the cache", async () => {
  serve({ ...done, from_cache: true });
  renderWithClient(<ProfilePanel tables={tables} />);
  expect(await screen.findByText(/^Cached from/)).toBeTruthy();
  expect(screen.getByTestId("profile-status").textContent).toContain("50,000 rows");
});

test("says when a profile is sampled", async () => {
  const profile = done.profile ? { ...done.profile, sampled: true, profiled_rows: 1000 } : null;
  serve({ ...done, profile });
  renderWithClient(<ProfilePanel tables={tables} />);
  expect(await screen.findByText("Sample of 1,000 rows")).toBeTruthy();
});

test("a running profile, like one an import started, shows up when it finishes", async () => {
  serve(running, running, done);
  renderWithClient(<ProfilePanel tables={tables} />);
  expect(await screen.findByText(/Profiling transactions/)).toBeTruthy();
  expect(await screen.findByTestId("profile-column-amount", {}, { timeout: 4000 })).toBeTruthy();
  expect(calls.length).toBe(3);
  expect(calls.every((c) => c.refresh === undefined)).toBe(true);
});

test("refresh profiles again once, then polls without refreshing", async () => {
  serve(done, running, done);
  renderWithClient(<ProfilePanel tables={tables} />);
  await screen.findByTestId("profile-column-amount");
  fireEvent.click(screen.getByRole("button", { name: "Refresh profile" }));
  expect(await screen.findByText(/Profiling transactions/)).toBeTruthy();
  await screen.findByTestId("profile-column-amount", {}, { timeout: 4000 });
  expect(calls.map((c) => c.refresh ?? false)).toEqual([false, true, false]);
});

test("values read plainly", () => {
  expect(show(1234.5)).toBe("1,234.5");
  expect(show("2026-03-02T00:00:00")).toBe("2026-03-02");
  expect(show("2026-03-02T10:11:12.5")).toBe("2026-03-02 10:11:12");
  expect(show("Today")).toBe("Today");
  expect(show(null)).toBe("null");
});
