import { screen } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import { useWorkbench } from "../../data/store";
import { renderWithClient as render } from "../../test-utils";
import { ResultsPane } from "./ResultsPane";

const noop = () => {};

beforeEach(() => {
  useWorkbench.setState({
    tabs: [{ id: "t1", title: "Query 1", sql: "" }],
    active: "t1",
    runs: {},
    loaded: true,
  });
});

test("an error shows its message and code", () => {
  useWorkbench.getState().updateRun("t1", {
    baseSql: "SELECT * FORM t",
    span: { from: 0, to: 15 },
    result: {
      status: "error",
      code: "query_failed",
      message:
        'The query failed: Parser Error: syntax error at or near "FORM". Fix the SQL and run it again.',
    },
  });
  render(<ResultsPane onCancel={noop} onRerun={noop} onExport={noop} onProfile={noop} />);
  expect(screen.getByRole("alert").textContent).toContain('syntax error at or near "FORM"');
  expect(screen.getByText("Error code: query_failed")).toBeTruthy();
});

test("a running query shows a Cancel button", () => {
  useWorkbench.getState().updateRun("t1", {
    result: { status: "running", startedAt: performance.now(), jobId: "job_1" },
  });
  render(<ResultsPane onCancel={noop} onRerun={noop} onExport={noop} onProfile={noop} />);
  expect(screen.getByText(/Running/)).toBeTruthy();
  expect(screen.getByRole("button", { name: /Cancel/ })).toBeTruthy();
});

test("a cancelled query says how long it ran", () => {
  useWorkbench.getState().updateRun("t1", { result: { status: "cancelled", elapsed: 1.25 } });
  render(<ResultsPane onCancel={noop} onRerun={noop} onExport={noop} onProfile={noop} />);
  expect(screen.getByText(/Cancelled after/).textContent).toBe("Cancelled after 1.25 s");
});

test("a finished query shows its row count and duration", () => {
  useWorkbench.getState().updateRun("t1", {
    baseSql: "SELECT * FROM t",
    sort: [{ column: 0, desc: true }],
    result: {
      status: "done",
      resultId: "res_000000000001",
      total: 50_000,
      columns: [{ name: "n", type: "BIGINT" }],
      elapsed: 0.21,
      ranSql: "SELECT * FROM (SELECT * FROM t) AS q ORDER BY 1 DESC",
    },
  });
  render(<ResultsPane onCancel={noop} onRerun={noop} onExport={noop} onProfile={noop} />);
  const status = screen.getByText("50,000").parentElement;
  expect(status?.textContent).toBe("50,000 rows in 0.21 s, sorted");
  expect(screen.getByRole("grid", { name: "Query result" })).toBeTruthy();
  expect(screen.getByRole("columnheader").getAttribute("aria-sort")).toBe("descending");
});
