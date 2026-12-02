import { CodeEditor, type EditorView, markedRanges } from "@stelle/ui";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import type { ExplainOut } from "../../api/types";
import type { ExplainState } from "../../data/inspector";
import fixture from "../../test-fixtures/explain-join.json";
import { ExplainPanel, editorSpanHandlers } from "./ExplainPanel";

// Another statement before the explained one, so positions are offset in the editor.
const PREFIX = "SELECT 42;\n\n";
const doc = `${PREFIX}${fixture.sql};`;
const explained: ExplainState = {
  status: "done",
  out: fixture.explain as ExplainOut,
  tabId: "t1",
  sql: fixture.sql,
  base: PREFIX.length,
};

afterEach(cleanup);

function setup(state: ExplainState = explained, current = true): EditorView {
  let view: EditorView | null = null;
  const handlers = editorSpanHandlers(
    () => view,
    () => state,
  );
  render(
    <>
      <CodeEditor
        label="SQL"
        value={doc}
        onReady={(v) => {
          view = v;
        }}
      />
      <ExplainPanel explain={state} current={current} onExplain={() => {}} handlers={handlers} />
    </>,
  );
  if (!view) throw new Error("the editor didn't start");
  return view;
}

const highlighted = (editor: EditorView) =>
  markedRanges(editor).highlight.map((r) => editor.state.sliceDoc(r.from, r.to));

test("hovering each item lights up its own text in the editor", () => {
  const editor = setup();
  const panel = screen.getByTestId("explain-panel");
  const items = within(panel)
    .getAllByRole("button")
    .filter((b) => b.dataset.start !== undefined);
  expect(items.length).toBeGreaterThan(10);
  const points = [...fixture.sql];
  for (const item of items) {
    fireEvent.mouseEnter(item);
    const want = points.slice(Number(item.dataset.start), Number(item.dataset.end)).join("");
    expect(highlighted(editor)).toEqual([want]);
    fireEvent.mouseLeave(item);
    expect(highlighted(editor)).toEqual([]);
  }
});

test("the three tables, both joins, the filter and the grouping highlight the right text", () => {
  const editor = setup();
  const expectations: [RegExp, string][] = [
    [/^transactions t\b/, "transactions t"],
    [/^big b\b/, "big b"],
    [/^transactions p\b/, "transactions p"],
    [/^inner join/, "JOIN big b ON b.customer_id = t.customer_id"],
    [/^left join/, "LEFT JOIN transactions p ON p.customer_id = t.counterparty_id"],
    [/^where/, "t.amount > 100"],
  ];
  for (const [name, text] of expectations) {
    fireEvent.mouseEnter(screen.getByRole("button", { name }));
    expect(highlighted(editor)).toEqual([text]);
  }
  const cte = within(screen.getByRole("region", { name: "CTE" })).getByRole("button");
  fireEvent.mouseEnter(cte);
  expect(highlighted(editor)[0]).toMatch(/^big AS \(\n {2}SELECT customer_id/);
});

test("clicking an item selects its text", () => {
  const editor = setup();
  fireEvent.click(screen.getByRole("button", { name: /^left join/ }));
  const { from, to } = editor.state.selection.main;
  expect(editor.state.sliceDoc(from, to)).toBe(
    "LEFT JOIN transactions p ON p.customer_id = t.counterparty_id",
  );
});

test("a stale breakdown says so and lights nothing up", () => {
  const editor = setup(explained, false);
  expect(screen.getByText(/The SQL has changed since/)).toBeTruthy();
  const join = screen.getByRole("button", { name: /^left join/ });
  expect(join.hasAttribute("disabled")).toBe(true);
  fireEvent.mouseEnter(join);
  expect(highlighted(editor)).toEqual([]);
});

test("warnings and parse errors are listed with where they are", () => {
  const out: ExplainOut = {
    ok: false,
    statement: null,
    error: { message: "Expected table name", start: 14, end: 15, line: 1, column: 15 },
    warnings: [],
  };
  setup({ ...explained, out, sql: "SELECT * FROM ;" });
  expect(screen.getByText("The SQL doesn't parse")).toBeTruthy();
  expect(screen.getByText("Expected table name")).toBeTruthy();
  expect(screen.getByText("Line 1, column 15")).toBeTruthy();
});
