import {
  Button,
  cn,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
  NotebookText,
  Pencil,
  Plus,
  Tooltip,
  Trash2,
  toast,
} from "@stelle/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { ApiError } from "../../api/client";
import type { NotebookInfo } from "../../api/types";
import {
  createNotebook,
  deleteNotebook,
  listNotebooks,
  NOTEBOOKS_KEY,
  renameNotebook,
} from "../../notebooks/api";

const message = (error: unknown) =>
  error instanceof ApiError ? error.message : "Something went wrong. Try again.";

function NameForm({
  label,
  initial,
  submit,
  onSubmit,
  onCancel,
}: {
  label: string;
  initial: string;
  submit: string;
  onSubmit: (name: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [name, setName] = useState(initial);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const send = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed || trimmed === initial) {
      onCancel();
      return;
    }
    setBusy(true);
    try {
      await onSubmit(trimmed);
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  };
  return (
    <form onSubmit={(e) => void send(e)} className="flex flex-col gap-1 px-2 py-1.5">
      <div className="flex items-center gap-1">
        <Input
          autoFocus
          aria-label={label}
          aria-invalid={error !== null}
          value={name}
          maxLength={80}
          placeholder="Name"
          onChange={(e) => {
            setName(e.target.value);
            setError(null);
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") onCancel();
          }}
          className="h-6 text-xs"
        />
        <Button type="submit" size="sm" variant="primary" disabled={busy}>
          {submit}
        </Button>
      </div>
      {error ? (
        <p role="alert" className="text-danger text-xs">
          {error}
        </p>
      ) : null}
    </form>
  );
}

/** Notebooks in the workspace: open one, make a new one, rename it, delete it. */
export function NotebookList({
  open,
  onOpen,
}: {
  open: string | null;
  onOpen: (name: string | null) => void;
}) {
  const queryClient = useQueryClient();
  const notebooks = useQuery({
    queryKey: NOTEBOOKS_KEY,
    queryFn: listNotebooks,
    refetchInterval: 5000,
  });
  const [creating, setCreating] = useState(false);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<NotebookInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const refresh = () => queryClient.invalidateQueries({ queryKey: NOTEBOOKS_KEY });

  const remove = async (target: NotebookInfo) => {
    setBusy(true);
    try {
      await deleteNotebook(target.name);
      if (open === target.name) onOpen(null);
      toast.success(`Deleted ${target.name}`);
      setDeleting(null);
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
      void refresh();
    }
  };

  const list = notebooks.data ?? [];
  return (
    <div className="flex h-full min-h-0 flex-col bg-raised">
      <div className="flex h-8 shrink-0 items-center border-line border-b pr-1 pl-3">
        <h2 className="font-medium text-sm">Notebooks</h2>
        <Tooltip content="New notebook">
          <Button
            size="icon-sm"
            variant="ghost"
            className="ml-auto"
            aria-label="New notebook"
            onClick={() => setCreating(true)}
          >
            <Plus />
          </Button>
        </Tooltip>
      </div>
      {creating ? (
        <NameForm
          label="Name of the new notebook"
          initial=""
          submit="Create"
          onCancel={() => setCreating(false)}
          onSubmit={async (name) => {
            await createNotebook(name);
            setCreating(false);
            void refresh();
            onOpen(name);
          }}
        />
      ) : null}
      <div className="min-h-0 flex-1 overflow-auto py-1">
        {notebooks.error ? (
          <p role="alert" className="px-3 py-2 text-danger text-sm">
            {message(notebooks.error)}
          </p>
        ) : notebooks.isPending ? (
          <p className="px-3 py-2 text-muted text-sm">Loading notebooks.</p>
        ) : list.length === 0 && !creating ? (
          <p className="px-3 py-2 text-muted text-sm">
            No notebooks yet. Make one with the plus button. Each is a Markdown file in notebooks/.
          </p>
        ) : (
          <ul aria-label="Notebooks">
            {list.map((notebook) =>
              renaming === notebook.name ? (
                <li key={notebook.name}>
                  <NameForm
                    label={`New name for ${notebook.name}`}
                    initial={notebook.name}
                    submit="Rename"
                    onCancel={() => setRenaming(null)}
                    onSubmit={async (name) => {
                      await renameNotebook(notebook.name, name);
                      setRenaming(null);
                      void refresh();
                      if (open === notebook.name) onOpen(name);
                    }}
                  />
                </li>
              ) : (
                <li
                  key={notebook.name}
                  className={cn(
                    "group flex h-7 items-center pr-1",
                    open === notebook.name ? "bg-accent-soft" : "hover:bg-sunken",
                  )}
                >
                  <button
                    type="button"
                    aria-current={open === notebook.name ? "page" : undefined}
                    onClick={() => onOpen(notebook.name)}
                    className="flex h-full min-w-0 flex-1 items-center gap-2 pl-3 text-left text-sm outline-none focus-visible:underline"
                  >
                    <NotebookText aria-hidden className="size-3.5 shrink-0 text-faint" />
                    <span className="truncate">{notebook.name}</span>
                    {notebook.unsaved ? (
                      <span
                        role="img"
                        aria-label="unsaved changes"
                        title="Unsaved changes"
                        className="size-1.5 shrink-0 rounded-full bg-warning"
                      />
                    ) : null}
                  </button>
                  <span className="flex opacity-0 focus-within:opacity-100 group-hover:opacity-100">
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      aria-label={`Rename ${notebook.name}`}
                      onClick={() => setRenaming(notebook.name)}
                    >
                      <Pencil />
                    </Button>
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      aria-label={`Delete ${notebook.name}`}
                      onClick={() => setDeleting(notebook)}
                    >
                      <Trash2 />
                    </Button>
                  </span>
                </li>
              ),
            )}
          </ul>
        )}
      </div>
      <Dialog open={deleting !== null} onOpenChange={(next) => !next && setDeleting(null)}>
        <DialogContent className="w-[min(28rem,calc(100vw-2rem))]">
          <DialogHeader>
            <DialogTitle>Delete {deleting?.name}?</DialogTitle>
            <DialogDescription>
              This deletes {deleting?.path}, its cached outputs and its views in the workspace
              database.
              {deleting?.unsaved ? " Its unsaved edits go too." : ""} It can't be undone from
              Stelle.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button onClick={() => setDeleting(null)}>Keep it</Button>
            <Button
              variant="danger"
              disabled={busy}
              onClick={() => deleting && void remove(deleting)}
            >
              Delete notebook
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
