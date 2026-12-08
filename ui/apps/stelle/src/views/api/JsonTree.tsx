import { ChevronDown, ChevronRight } from "@stelle/ui";
import { useState } from "react";

const SHOW_ITEMS = 200;

function Leaf({ value }: { value: unknown }) {
  if (value === null) return <span className="text-muted">null</span>;
  if (typeof value === "string")
    return <span className="break-all text-success">{JSON.stringify(value)}</span>;
  if (typeof value === "number") return <span className="tabular text-accent">{value}</span>;
  if (typeof value === "boolean") return <span className="text-warning">{String(value)}</span>;
  return <span>{String(value)}</span>;
}

function Node({
  name,
  value,
  depth,
  openDepth,
}: {
  name: string | null;
  value: unknown;
  depth: number;
  openDepth: number;
}) {
  const branch = value !== null && typeof value === "object";
  const [open, setOpen] = useState(depth < openDepth);
  const [shown, setShown] = useState(SHOW_ITEMS);
  const label =
    name === null ? null : (
      <span className="text-fg">
        {name}
        <span className="text-faint">: </span>
      </span>
    );
  if (!branch) {
    return (
      <div className="pl-4 font-mono text-sm leading-6">
        {label}
        <Leaf value={value} />
      </div>
    );
  }
  const isArray = Array.isArray(value);
  const entries: [string, unknown][] = isArray
    ? (value as unknown[]).map((v, i) => [String(i), v])
    : Object.entries(value as Record<string, unknown>);
  const summary = isArray ? `[${entries.length}]` : `{${entries.length}}`;
  return (
    <div className="font-mono text-sm leading-6">
      <button
        type="button"
        className="flex items-center gap-0.5 rounded-xs text-left hover:bg-sunken"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {open ? (
          <ChevronDown className="size-3.5 text-faint" aria-hidden />
        ) : (
          <ChevronRight className="size-3.5 text-faint" aria-hidden />
        )}
        {label}
        <span className="text-faint">{summary}</span>
      </button>
      {open ? (
        <div className={"ml-1.5 border-line border-l"}>
          {entries.slice(0, shown).map(([key, child]) => (
            <Node key={key} name={key} value={child} depth={depth + 1} openDepth={openDepth} />
          ))}
          {entries.length > shown ? (
            <button
              type="button"
              className="pl-4 text-accent text-xs hover:underline"
              onClick={() => setShown(shown + SHOW_ITEMS)}
            >
              Show {Math.min(SHOW_ITEMS, entries.length - shown)} more of {entries.length - shown}
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

/** A JSON value as a tree that folds. Long arrays and objects show in pages of 200. */
export function JsonTree({ value, openDepth = 2 }: { value: unknown; openDepth?: number }) {
  return (
    <section className="p-2" aria-label="JSON">
      <Node name={null} value={value} depth={0} openDepth={openDepth} />
    </section>
  );
}
