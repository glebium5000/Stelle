import { ResizableGroup, ResizableHandle, ResizablePanel, type Theme } from "@stelle/ui";
import { NotebookList } from "./NotebookList";
import { NotebookView } from "./NotebookView";

/** Notebooks on the left, the open one on the right. */
export function NotebooksScreen({
  open,
  onOpen,
  theme,
}: {
  open: string | null;
  onOpen: (name: string | null) => void;
  /** The theme the shell applied, so charts redraw when it changes. */
  theme: Theme;
}) {
  return (
    <ResizableGroup orientation="horizontal" id="notebooks-main">
      <ResizablePanel id="notebook-list" defaultSize="18%" minSize={180} maxSize="40%">
        <NotebookList open={open} onOpen={onOpen} />
      </ResizablePanel>
      <ResizableHandle />
      <ResizablePanel id="notebook" minSize="40%">
        {open ? (
          <NotebookView key={open} name={open} theme={theme} />
        ) : (
          <p className="p-4 text-muted text-sm">
            Pick a notebook on the left, or make a new one. A notebook keeps prose, SQL cells,
            Python cells and charts in one Markdown file.
          </p>
        )}
      </ResizablePanel>
    </ResizableGroup>
  );
}
