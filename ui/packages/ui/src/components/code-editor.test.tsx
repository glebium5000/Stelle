import { render } from "@testing-library/react";
import { expect, test } from "vitest";
import {
  CodeEditor,
  clearHighlight,
  clearMarks,
  type EditorView,
  highlightRange,
  markedRanges,
  markRanges,
  selectRange,
} from "./code-editor";

function editor(doc: string): EditorView {
  let view: EditorView | null = null;
  render(
    <CodeEditor
      label="SQL"
      value={doc}
      onReady={(v) => {
        view = v;
      }}
    />,
  );
  if (!view) throw new Error("no view");
  return view;
}

const text = (view: EditorView, r: { from: number; to: number }) =>
  view.state.sliceDoc(r.from, r.to);

test("several marks and one highlight can show at once", () => {
  const view = editor("SELECT a FROM t WHERE b = 1");
  markRanges(view, [
    { from: 7, to: 8, className: "cm-warning-range" },
    { from: 22, to: 23 },
  ]);
  highlightRange(view, 14, 15);
  const { marks, highlight } = markedRanges(view);
  expect(marks.map((m) => [text(view, m), m.className])).toEqual([
    ["a", "cm-warning-range"],
    ["b", "cm-error-range"],
  ]);
  expect(highlight.map((h) => text(view, h))).toEqual(["t"]);
  clearHighlight(view);
  expect(markedRanges(view).highlight).toEqual([]);
  expect(markedRanges(view).marks).toHaveLength(2);
  clearMarks(view);
  expect(markedRanges(view).marks).toEqual([]);
});

test("ranges past the end are clamped, and typing clears marks", () => {
  const view = editor("SELECT 1");
  highlightRange(view, 7, 99);
  expect(markedRanges(view).highlight.map((h) => text(view, h))).toEqual(["1"]);
  markRanges(view, [{ from: 0, to: 6 }]);
  view.dispatch({ changes: { from: 8, insert: "0" } });
  expect(markedRanges(view)).toEqual({ marks: [], highlight: [] });
});

test("select range selects the text", () => {
  const view = editor("SELECT a FROM t");
  selectRange(view, 14, 15);
  const { from, to } = view.state.selection.main;
  expect(view.state.sliceDoc(from, to)).toBe("t");
});
