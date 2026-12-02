import {
  autocompletion,
  closeBrackets,
  closeBracketsKeymap,
  completionKeymap,
} from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { PostgreSQL, SQLDialect, type SQLNamespace, sql } from "@codemirror/lang-sql";
import {
  bracketMatching,
  HighlightStyle,
  indentOnInput,
  syntaxHighlighting,
} from "@codemirror/language";
import { highlightSelectionMatches, searchKeymap } from "@codemirror/search";
import {
  Compartment,
  EditorState,
  type Extension,
  Prec,
  StateEffect,
  StateField,
} from "@codemirror/state";
import {
  Decoration,
  type DecorationSet,
  drawSelection,
  EditorView,
  highlightActiveLine,
  highlightActiveLineGutter,
  type KeyBinding,
  keymap,
  lineNumbers,
  placeholder as placeholderExt,
} from "@codemirror/view";
import { tags as t } from "@lezer/highlight";
import { useEffect, useRef } from "react";
import { cn } from "../lib/cn";
import { columnCompletion } from "../lib/sql-completion";

export type { SQLNamespace };
export { EditorView };

const DUCKDB_KEYWORDS =
  "describe summarize pivot unpivot qualify asof positional anti semi struct list map union_by_name exclude replace columns sample using macro";

/** PostgreSQL's dialect with DuckDB's extra keywords. Close enough for highlighting. */
export const DuckDB = SQLDialect.define({
  ...PostgreSQL.spec,
  keywords: `${PostgreSQL.spec.keywords ?? ""} ${DUCKDB_KEYWORDS}`,
});

const highlight = HighlightStyle.define([
  { tag: t.keyword, color: "var(--st-accent)", fontWeight: "600" },
  { tag: [t.string, t.special(t.string)], color: "var(--st-success)" },
  { tag: [t.number, t.bool, t.null], color: "var(--st-warning)" },
  { tag: t.comment, color: "var(--st-faint)", fontStyle: "italic" },
  { tag: [t.typeName, t.standard(t.name)], color: "var(--st-muted)" },
  { tag: t.operator, color: "var(--st-muted)" },
  { tag: t.special(t.name), color: "var(--st-danger)" },
]);

const theme = EditorView.theme({
  "&": { height: "100%", backgroundColor: "var(--st-surface)", color: "var(--st-fg)" },
  ".cm-scroller": { fontFamily: "var(--font-mono)", fontSize: "13px", lineHeight: "20px" },
  ".cm-content": { caretColor: "var(--st-fg)", padding: "6px 0" },
  ".cm-gutters": {
    backgroundColor: "var(--st-surface)",
    color: "var(--st-faint)",
    border: "none",
    borderRight: "1px solid var(--st-line)",
  },
  ".cm-activeLine": { backgroundColor: "color-mix(in srgb, var(--st-sunken) 55%, transparent)" },
  ".cm-activeLineGutter": { backgroundColor: "transparent", color: "var(--st-fg)" },
  "&.cm-focused": { outline: "none" },
  "&.cm-focused .cm-cursor": { borderLeftColor: "var(--st-fg)" },
  ".cm-selectionBackground, &.cm-focused .cm-selectionBackground, ::selection": {
    backgroundColor: "var(--st-accent-soft) !important",
  },
  ".cm-placeholder": { color: "var(--st-faint)" },
  ".cm-tooltip": {
    backgroundColor: "var(--st-raised)",
    border: "1px solid var(--st-line)",
    borderRadius: "5px",
    boxShadow: "var(--st-shadow-overlay)",
  },
  ".cm-tooltip-autocomplete > ul": { fontFamily: "var(--font-mono)", fontSize: "12px" },
  ".cm-tooltip-autocomplete > ul > li[aria-selected]": {
    backgroundColor: "var(--st-accent-soft)",
    color: "var(--st-fg)",
  },
  ".cm-completionDetail": { color: "var(--st-faint)", fontStyle: "normal", marginLeft: "1em" },
  ".cm-error-range": {
    textDecoration: "underline wavy var(--st-danger)",
    textUnderlineOffset: "3px",
    backgroundColor: "var(--st-danger-soft)",
  },
  ".cm-warning-range": {
    textDecoration: "underline wavy var(--st-warning)",
    textUnderlineOffset: "3px",
    backgroundColor: "var(--st-warning-soft)",
  },
  ".cm-highlight-range": {
    backgroundColor: "var(--st-accent-soft)",
    boxShadow: "inset 0 -2px 0 var(--st-accent)",
  },
  ".cm-run-flash": { backgroundColor: "var(--st-accent-soft)" },
});

// Marked ranges: a query error, explain's warnings, or the statement that just ran.

export type MarkedRange = { from: number; to: number; className?: string };

const setMarks = StateEffect.define<readonly MarkedRange[]>();

function clamp(view: EditorView, from: number, to: number): [number, number] {
  const len = view.state.doc.length;
  const a = Math.max(0, Math.min(from, len));
  return [a, Math.max(a, Math.min(to, len))];
}

function decorations(ranges: readonly MarkedRange[]): DecorationSet {
  const list = ranges
    .filter((r) => r.to > r.from)
    .map((r) => Decoration.mark({ class: r.className ?? "cm-error-range" }).range(r.from, r.to));
  return list.length ? Decoration.set(list, true) : Decoration.none;
}

const marks = StateField.define<DecorationSet>({
  create: () => Decoration.none,
  update(value, tr) {
    let next = value.map(tr.changes);
    for (const effect of tr.effects) {
      if (effect.is(setMarks)) next = decorations(effect.value);
    }
    // Typing clears the marks: their positions no longer mean anything.
    return tr.docChanged ? Decoration.none : next;
  },
  provide: (field) => EditorView.decorations.from(field),
});

/** Underline a range, such as the part of the SQL an error points at. */
export function markRange(
  view: EditorView,
  from: number,
  to: number,
  className = "cm-error-range",
) {
  markRanges(view, [{ from, to, className }]);
}

/** Underline several ranges at once, replacing any marks already shown. */
export function markRanges(view: EditorView, ranges: readonly MarkedRange[]) {
  const clamped = ranges.map((r) => {
    const [from, to] = clamp(view, r.from, r.to);
    return { ...r, from, to };
  });
  view.dispatch({ effects: setMarks.of(clamped) });
}

export function clearMarks(view: EditorView) {
  view.dispatch({ effects: setMarks.of([]) });
}

// The highlight: one range lit up while the pointer is over the item it belongs to.

const setHighlight = StateEffect.define<{ from: number; to: number } | null>();

const highlightField = StateField.define<DecorationSet>({
  create: () => Decoration.none,
  update(value, tr) {
    let next = value.map(tr.changes);
    for (const effect of tr.effects) {
      if (effect.is(setHighlight)) {
        next =
          effect.value && effect.value.to > effect.value.from
            ? Decoration.set([
                Decoration.mark({ class: "cm-highlight-range" }).range(
                  effect.value.from,
                  effect.value.to,
                ),
              ])
            : Decoration.none;
      }
    }
    return tr.docChanged ? Decoration.none : next;
  },
  provide: (field) => EditorView.decorations.from(field),
});

/** Light up a range and scroll it into view, without moving the cursor. */
export function highlightRange(view: EditorView, from: number, to: number) {
  const [a, b] = clamp(view, from, to);
  view.dispatch({
    effects: [setHighlight.of({ from: a, to: b }), EditorView.scrollIntoView(a, { y: "nearest" })],
  });
}

export function clearHighlight(view: EditorView) {
  view.dispatch({ effects: setHighlight.of(null) });
}

/** Select a range, scroll to it and focus the editor. */
export function selectRange(view: EditorView, from: number, to: number) {
  const [a, b] = clamp(view, from, to);
  view.dispatch({
    selection: { anchor: a, head: b },
    effects: EditorView.scrollIntoView(a, { y: "center" }),
  });
  view.focus();
}

/** The current marks and highlight, as plain ranges. For tests. */
export function markedRanges(view: EditorView): { marks: MarkedRange[]; highlight: MarkedRange[] } {
  const read = (set: DecorationSet) => {
    const out: MarkedRange[] = [];
    set.between(0, view.state.doc.length, (from, to, deco) => {
      out.push({ from, to, className: String(deco.spec.class ?? "") });
    });
    return out;
  };
  return {
    marks: read(view.state.field(marks)),
    highlight: read(view.state.field(highlightField)),
  };
}

export type CodeEditorProps = {
  value: string;
  onChange?: (value: string) => void;
  /** Completion schema: `{ table: ["col", ...] }`, nested for schemas. */
  schema?: SQLNamespace;
  /** Extra key bindings, checked before the defaults. */
  keys?: readonly KeyBinding[];
  placeholder?: string;
  label: string;
  className?: string;
  onReady?: (view: EditorView) => void;
};

/**
 * CodeMirror 6 with Stelle's theme and DuckDB SQL. Uncontrolled after mount: `value`
 * seeds the document, so give the editor a `key` to load a different one.
 */
export function CodeEditor({
  value,
  onChange,
  schema,
  keys = [],
  placeholder,
  label,
  className,
  onReady,
}: CodeEditorProps) {
  const host = useRef<HTMLDivElement>(null);
  const viewRef = useRef<EditorView | null>(null);
  const language = useRef(new Compartment());
  const bindings = useRef(new Compartment());
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  const schemaRef = useRef(schema);
  schemaRef.current = schema;

  // biome-ignore lint/correctness/useExhaustiveDependencies: the view is created once; later props go through compartments
  useEffect(() => {
    if (!host.current) return;
    const extensions: Extension[] = [
      lineNumbers(),
      highlightActiveLineGutter(),
      history(),
      drawSelection(),
      indentOnInput(),
      bracketMatching(),
      closeBrackets(),
      autocompletion({ icons: false }),
      highlightActiveLine(),
      highlightSelectionMatches(),
      syntaxHighlighting(highlight),
      bindings.current.of(Prec.highest(keymap.of(keys))),
      keymap.of([
        ...closeBracketsKeymap,
        ...defaultKeymap,
        ...searchKeymap,
        ...historyKeymap,
        ...completionKeymap,
        indentWithTab,
      ]),
      language.current.of(sql({ dialect: DuckDB, schema, upperCaseKeywords: true })),
      DuckDB.language.data.of({ autocomplete: columnCompletion(() => schemaRef.current) }),
      marks,
      highlightField,
      theme,
      EditorView.contentAttributes.of({ "aria-label": label }),
      EditorView.updateListener.of((update) => {
        if (update.docChanged) onChangeRef.current?.(update.state.doc.toString());
      }),
    ];
    if (placeholder) extensions.push(placeholderExt(placeholder));
    const view = new EditorView({
      state: EditorState.create({ doc: value, extensions }),
      parent: host.current,
    });
    viewRef.current = view;
    onReady?.(view);
    return () => {
      view.destroy();
      viewRef.current = null;
    };
  }, []);

  useEffect(() => {
    viewRef.current?.dispatch({
      effects: language.current.reconfigure(
        sql({ dialect: DuckDB, schema, upperCaseKeywords: true }),
      ),
    });
  }, [schema]);

  useEffect(() => {
    viewRef.current?.dispatch({
      effects: bindings.current.reconfigure(Prec.highest(keymap.of(keys))),
    });
  }, [keys]);

  return <div ref={host} className={cn("h-full min-h-0 overflow-hidden", className)} />;
}
