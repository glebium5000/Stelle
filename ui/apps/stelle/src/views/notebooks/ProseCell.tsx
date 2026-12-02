import { Button, CodeEditor, Markdown, Pencil, Trash2 } from "@stelle/ui";
import { useEffect, useMemo, useRef, useState } from "react";
import type { NotebookCell } from "../../api/types";

/**
 * Prose reads as Markdown. Click it, or press Enter on it, to edit the Markdown in
 * place. Leaving the editor, Escape or Ctrl+Enter shows it rendered again.
 */
export function ProseCell({
  cell,
  source,
  startEditing,
  onSource,
  onFocus,
  onBlur,
  onDelete,
}: {
  cell: NotebookCell;
  source: string;
  startEditing: boolean;
  onSource: (source: string) => void;
  onFocus: () => void;
  onBlur: () => void;
  onDelete: () => void;
}) {
  const [editing, setEditing] = useState(startEditing);
  const done = useRef(() => {});
  done.current = () => {
    setEditing(false);
    onBlur();
  };
  useEffect(() => {
    if (startEditing) setEditing(true);
  }, [startEditing]);
  const keys = useMemo(() => {
    const finish = () => {
      done.current();
      return true;
    };
    return [
      { key: "Escape", run: finish },
      { key: "Mod-Enter", run: finish },
    ];
  }, []);

  if (editing) {
    return (
      <section
        id={`cell-${cell.key}`}
        aria-label="Text cell, editing"
        data-kind="prose"
        className="border-accent border-l-2 bg-surface py-1 pr-3 pl-2"
        onFocus={onFocus}
      >
        <CodeEditor
          label="Markdown editor"
          language="text"
          value={source}
          keys={keys}
          autoHeight
          wrap
          gutter={false}
          focusOnMount
          placeholder="Write Markdown. Leave it empty to remove this text."
          onChange={onSource}
          onBlur={() => done.current()}
        />
      </section>
    );
  }
  return (
    <section
      id={`cell-${cell.key}`}
      aria-label="Text cell"
      data-kind="prose"
      className="group relative px-3 py-1"
    >
      {/* biome-ignore lint/a11y/useSemanticElements: the rendered Markdown holds links, which a button can't */}
      <div
        role="button"
        tabIndex={0}
        aria-label="Edit this text"
        title="Click to edit"
        onClick={(event) => {
          if (!(event.target as HTMLElement).closest("a")) setEditing(true);
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter" && event.target === event.currentTarget) {
            event.preventDefault();
            setEditing(true);
          }
        }}
        className="cursor-text rounded-sm outline-none focus-visible:outline-2 focus-visible:outline-accent"
      >
        <Markdown source={source} />
      </div>
      <div className="absolute top-1 right-2 flex gap-0.5 opacity-0 focus-within:opacity-100 group-hover:opacity-100">
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label="Edit text"
          onClick={() => setEditing(true)}
        >
          <Pencil />
        </Button>
        <Button size="icon-sm" variant="ghost" aria-label="Delete text" onClick={onDelete}>
          <Trash2 />
        </Button>
      </div>
    </section>
  );
}
