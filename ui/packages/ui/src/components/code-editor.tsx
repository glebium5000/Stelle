import {
  autocompletion,
  closeBrackets,
  closeBracketsKeymap,
  completionKeymap,
} from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { json } from "@codemirror/lang-json";
import { python } from "@codemirror/lang-python";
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

/** An editor that is as tall as its text, for notebook cells. The page scrolls, not the editor. */
const autoHeightTheme = EditorView.theme({
  "&": { height: "auto" },
  ".cm-scroller": { overflow: "visible" },
  ".cm-content": { minHeight: "20px" },
});

const fillTheme = EditorView.theme({ "&": { height: "100%" } });

const theme = EditorView.theme({
  "&": { backgroundColor: "var(--st-surface)", color: "var(--st-fg)" },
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

export type EditorLanguage = "sql" | "python" | "json" | "text";

export type CodeEditorProps = {
  value: string;
  onChange?: (value: string) => void;
  /** What the text is, for highlighting. SQL by default. */
  language?: EditorLanguage;
  /** Completion schema for SQL: `{ table: ["col", ...] }`, nested for schemas. */
  schema?: SQLNamespace;
  /** Extra key bindings, checked before the defaults. */
  keys?: readonly KeyBinding[];
  placeholder?: string;
  label: string;
  className?: string;
  /** Grow with the text instead of filling the parent and scrolling inside it. */
  autoHeight?: boolean;
  /** Replace the text when `value` changes to something the editor doesn't hold. */
  syncValue?: boolean;
  /** Line numbers in the gutter. On by default. */
  gutter?: boolean;
  /** Wrap long lines, for prose. */
  wrap?: boolean;
  /** Focus the editor when it mounts. */
  focusOnMount?: boolean;
  onBlur?: (view: EditorView) => void;
  onReady?: (view: EditorView) => void;
};

function languageExtension(language: EditorLanguage, schema: SQLNamespace | undefined): Extension {
  if (language === "python") return python();
  if (language === "json") return json();
  if (language === "text") return [];
  return sql({ dialect: DuckDB, schema, upperCaseKeywords: true });
}

/**
 * CodeMirror 6 with Stelle's theme. Uncontrolled after mount: `value` seeds the
 * document, so give the editor a `key` to load a different one, or set `syncValue`.
 */
export function CodeEditor({
  value,
  onChange,
  language = "sql",
  schema,
  keys = [],
  placeholder,
  label,
  className,
  autoHeight = false,
  syncValue = false,
  gutter = true,
  wrap = false,
  focusOnMount = false,
  onBlur,
  onReady,
}: CodeEditorProps) {
  const host = useRef<HTMLDivElement>(null);
  const viewRef = useRef<EditorView | null>(null);
  const languageSlot = useRef(new Compartment());
  const bindings = useRef(new Compartment());
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  const onBlurRef = useRef(onBlur);
  onBlurRef.current = onBlur;
  const schemaRef = useRef(schema);
  schemaRef.current = schema;
  /** True while the editor is being filled from `value`, which isn't the user typing. */
  const syncing = useRef(false);

  // biome-ignore lint/correctness/useExhaustiveDependencies: the view is created once; later props go through compartments
  useEffect(() => {
    if (!host.current) return;
    const extensions: Extension[] = [
      highlightActiveLineGutter(),
      history(),
      drawSelection(),
      indentOnInput(),
      bracketMatching(),
      closeBrackets(),
      autocompletion({ icons: false }),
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
      languageSlot.current.of(languageExtension(language, schema)),
      marks,
      highlightField,
      theme,
      autoHeight ? autoHeightTheme : fillTheme,
      EditorView.contentAttributes.of({ "aria-label": label }),
      EditorView.updateListener.of((update) => {
        if (update.docChanged && !syncing.current) {
          onChangeRef.current?.(update.state.doc.toString());
        }
      }),
      EditorView.domEventHandlers({
        blur: (_event, view) => {
          onBlurRef.current?.(view);
        },
      }),
    ];
    if (gutter) extensions.unshift(lineNumbers());
    // In a column of cells, a tinted line in every unfocused editor is noise.
    if (!autoHeight) extensions.push(highlightActiveLine());
    if (wrap) extensions.push(EditorView.lineWrapping);
    if (language === "sql") {
      extensions.push(
        DuckDB.language.data.of({ autocomplete: columnCompletion(() => schemaRef.current) }),
      );
    }
    if (placeholder) extensions.push(placeholderExt(placeholder));
    const view = new EditorView({
      state: EditorState.create({ doc: value, extensions }),
      parent: host.current,
    });
    viewRef.current = view;
    if (focusOnMount) view.focus();
    onReady?.(view);
    return () => {
      view.destroy();
      viewRef.current = null;
    };
  }, []);

  useEffect(() => {
    viewRef.current?.dispatch({
      effects: languageSlot.current.reconfigure(languageExtension(language, schema)),
    });
  }, [language, schema]);

  useEffect(() => {
    viewRef.current?.dispatch({
      effects: bindings.current.reconfigure(Prec.highest(keymap.of(keys))),
    });
  }, [keys]);

  useEffect(() => {
    const view = viewRef.current;
    if (!syncValue || !view || view.state.doc.toString() === value) return;
    syncing.current = true;
    try {
      view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: value } });
    } finally {
      syncing.current = false;
    }
  }, [value, syncValue]);

  return (
    <div
      ref={host}
      className={cn(autoHeight ? "min-h-0" : "h-full min-h-0 overflow-hidden", className)}
    />
  );
}
