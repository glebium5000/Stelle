import {
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Field,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@stelle/ui";
import { type FormEvent, useEffect, useState } from "react";
import { ApiError } from "../../api/client";

/** Pick a collection and a name for a request that has no file yet. */
export function SaveAsDialog({
  open,
  onOpenChange,
  collections,
  initialCollection,
  initialName,
  onSave,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  collections: string[];
  initialCollection: string | null;
  initialName: string;
  onSave: (collection: string, name: string) => Promise<void>;
}) {
  const [collection, setCollection] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setCollection(
      initialCollection && collections.includes(initialCollection)
        ? initialCollection
        : (collections[0] ?? ""),
    );
    setName(initialName);
    setError(null);
  }, [open, initialCollection, initialName, collections]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await onSave(collection, name.trim());
      onOpenChange(false);
    } catch (e) {
      setError(e instanceof ApiError || e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(28rem,calc(100vw-2rem))]">
        <form onSubmit={submit} className="flex min-h-0 flex-col">
          <DialogHeader>
            <DialogTitle>Save the request</DialogTitle>
            <DialogDescription>
              {collections.length
                ? "Stelle writes it as a YAML file at the top of the collection. Drag it into a folder afterwards."
                : "There's no collection to save it in. Make one in the panel on the left first."}
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="flex flex-col gap-3">
            <Field label="Collection" htmlFor="save-collection">
              <Select value={collection} onValueChange={setCollection}>
                <SelectTrigger id="save-collection" disabled={!collections.length}>
                  <SelectValue placeholder="No collections" />
                </SelectTrigger>
                <SelectContent>
                  {collections.map((c) => (
                    <SelectItem key={c} value={c}>
                      {c}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field label="Name" htmlFor="save-name">
              <Input
                id="save-name"
                autoFocus
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </Field>
          </DialogBody>
          <DialogFooter>
            {error ? (
              <p className="mr-auto max-w-[40ch] text-danger text-xs" role="alert">
                {error}
              </p>
            ) : null}
            <Button type="submit" variant="primary" disabled={busy || !collection || !name.trim()}>
              Save
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
