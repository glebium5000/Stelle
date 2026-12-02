import {
  Badge,
  Button,
  clearHighlight,
  cn,
  type EditorView,
  highlightRange,
  ListTree,
  LoaderCircle,
  selectRange,
  TriangleExclamationPoint,
} from "@stelle/ui";
import { useMemo } from "react";
import type { ExplainProblem } from "../../api/types";
import { type ExplainRow, editorRange, explainSections, sentenceParts } from "../../data/explain";
import type { ExplainState } from "../../data/inspector";

/** A sentence with the SQL names it quotes in backticks set as code. */
export function Sentence({ text }: { text: string }) {
  return (
    <>
      {sentenceParts(text).map((part, i) =>
        part.code ? (
          // biome-ignore lint/suspicious/noArrayIndexKey: parts are positional
          <code key={i} className="rounded-xs bg-sunken px-0.5 font-mono text-[0.92em]">
            {part.text}
          </code>
        ) : (
          // biome-ignore lint/suspicious/noArrayIndexKey: parts are positional
          <span key={i}>{part.text}</span>
        ),
      )}
    </>
  );
}

export type SpanHandlers = {
  /** Light up a range of the explained SQL, in explain's offsets. */
  onHighlight: (start: number, end: number) => void;
  onClearHighlight: () => void;
  /** Select a range of the explained SQL in the editor. */
  onSelect: (start: number, end: number) => void;
};

/** Handlers that light up and select explained parts in an editor. */
export function editorSpanHandlers(
  getView: () => EditorView | null,
  getExplain: () => ExplainState,
): SpanHandlers {
  const range = (start: number, end: number) => {
    const state = getExplain();
    const view = getView();
    return state.status === "done" && view ? { view, ...editorRange(state, start, end) } : null;
  };
  return {
    onHighlight: (start, end) => {
      const r = range(start, end);
      if (r) highlightRange(r.view, r.from, r.to);
    },
    onClearHighlight: () => {
      const view = getView();
      if (view) clearHighlight(view);
    },
    onSelect: (start, end) => {
      const r = range(start, end);
      if (r) selectRange(r.view, r.from, r.to);
    },
  };
}

function Item({
  row,
  current,
  handlers,
}: {
  row: ExplainRow;
  current: boolean;
  handlers: SpanHandlers;
}) {
  const light = () => current && handlers.onHighlight(row.start, row.end);
  return (
    <li>
      <button
        type="button"
        disabled={!current}
        data-start={row.start}
        data-end={row.end}
        onMouseEnter={light}
        onFocus={light}
        onMouseLeave={handlers.onClearHighlight}
        onBlur={handlers.onClearHighlight}
        onClick={() => handlers.onSelect(row.start, row.end)}
        className={cn(
          "flex w-full flex-col items-start gap-0.5 rounded-sm px-2 py-1 text-left",
          "enabled:hover:bg-accent-soft enabled:focus-visible:bg-accent-soft",
          "disabled:cursor-default",
        )}
      >
        <span className="font-medium text-xs">{row.title}</span>
        <span className="text-muted text-xs leading-4">
          <Sentence text={row.sentence} />
        </span>
      </button>
    </li>
  );
}

function Problem({
  problem,
  tone,
  current,
  handlers,
}: {
  problem: ExplainProblem;
  tone: "danger" | "warning";
  current: boolean;
  handlers: SpanHandlers;
}) {
  const { start, end } = problem;
  const where =
    problem.line !== null && problem.column !== null
      ? `Line ${problem.line}, column ${problem.column}`
      : null;
  const content = (
    <>
      <span className={cn("text-xs", tone === "danger" ? "text-danger" : "text-warning")}>
        <Sentence text={problem.message} />
      </span>
      {where ? <span className="tabular text-2xs text-faint">{where}</span> : null}
    </>
  );
  if (start === null || end === null) {
    return <li className="flex flex-col gap-0.5 px-2 py-1">{content}</li>;
  }
  return (
    <li>
      <button
        type="button"
        disabled={!current}
        onClick={() => handlers.onSelect(start, Math.max(end, start + 1))}
        className="flex w-full flex-col items-start gap-0.5 rounded-sm px-2 py-1 text-left enabled:hover:bg-sunken"
      >
        {content}
      </button>
    </li>
  );
}

export function ExplainPanel({
  explain,
  current,
  onExplain,
  handlers,
}: {
  explain: ExplainState;
  /** False once the explained SQL has changed in the editor. */
  current: boolean;
  onExplain: () => void;
  handlers: SpanHandlers;
}) {
  const sections = useMemo(
    () =>
      explain.status === "done" && explain.out.statement?.query
        ? explainSections(explain.out.statement.query)
        : [],
    [explain],
  );

  if (explain.status === "idle") {
    return (
      <div className="flex flex-col items-start gap-2 p-3 text-muted text-sm">
        <p>Explain breaks the statement under the cursor into its parts, without running it.</p>
        <Button size="sm" onClick={onExplain}>
          <ListTree /> Explain
        </Button>
      </div>
    );
  }
  if (explain.status === "running") {
    return (
      <p className="flex items-center gap-1.5 p-3 text-muted text-sm">
        <LoaderCircle className="size-3.5 animate-spin text-accent" aria-hidden /> Explaining.
      </p>
    );
  }
  if (explain.status === "error") {
    return (
      <div className="p-3" role="alert">
        <p className="text-danger text-sm">{explain.message}</p>
        <p className="mt-1 text-faint text-xs">Error code: {explain.code}</p>
      </div>
    );
  }

  const { out } = explain;
  const statement = out.statement;
  return (
    <div className="flex h-full min-h-0 flex-col">
      {!current ? (
        <div className="flex shrink-0 items-center gap-2 border-line border-b bg-warning-soft px-3 py-1.5 text-warning text-xs">
          <span className="flex-1">
            The SQL has changed since. Explain it again to see where each part is.
          </span>
          <Button size="sm" onClick={onExplain}>
            Explain again
          </Button>
        </div>
      ) : null}
      <div className="min-h-0 flex-1 overflow-auto py-1" data-testid="explain-panel">
        {statement ? (
          <div className="px-1 pb-1">
            <button
              type="button"
              disabled={!current}
              onMouseEnter={() => current && handlers.onHighlight(statement.start, statement.end)}
              onMouseLeave={handlers.onClearHighlight}
              onClick={() => handlers.onSelect(statement.start, statement.end)}
              className="flex w-full flex-col items-start gap-1 rounded-sm px-2 py-1.5 text-left enabled:hover:bg-accent-soft"
            >
              <Badge tone="accent">{statement.type.replaceAll("_", " ")}</Badge>
              <span className="text-sm">
                <Sentence text={statement.sentence} />
              </span>
            </button>
          </div>
        ) : null}
        {out.error ? (
          <section aria-label="Parse error" className="px-1">
            <h2 className="px-2 pt-2 pb-0.5 font-medium text-danger text-xs">
              The SQL doesn't parse
            </h2>
            <ul>
              <Problem problem={out.error} tone="danger" current={current} handlers={handlers} />
            </ul>
          </section>
        ) : null}
        {out.warnings.length ? (
          <section aria-label="Warnings" className="px-1">
            <h2 className="flex items-center gap-1 px-2 pt-2 pb-0.5 font-medium text-warning text-xs">
              <TriangleExclamationPoint className="size-3.5" aria-hidden />
              {out.warnings.length === 1 ? "1 warning" : `${out.warnings.length} warnings`}
            </h2>
            <ul>
              {out.warnings.map((w, i) => (
                <Problem
                  // biome-ignore lint/suspicious/noArrayIndexKey: warnings are positional
                  key={i}
                  problem={w}
                  tone="warning"
                  current={current}
                  handlers={handlers}
                />
              ))}
            </ul>
          </section>
        ) : null}
        {sections.map((section) => (
          <section
            key={section.key}
            aria-label={section.title}
            className="px-1"
            style={{ marginLeft: `${section.depth * 0.75}rem` }}
          >
            <h2
              className={cn(
                "px-2 pt-2 pb-0.5 font-medium text-faint text-xs",
                section.depth > 0 && "border-line border-l",
              )}
            >
              {section.title}
            </h2>
            <ul className={cn(section.depth > 0 && "border-line border-l")}>
              {section.rows.map((row) => (
                <Item key={row.key} row={row} current={current} handlers={handlers} />
              ))}
            </ul>
          </section>
        ))}
      </div>
    </div>
  );
}
