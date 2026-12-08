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
  toast,
} from "@stelle/ui";
import { type FormEvent, useEffect, useState } from "react";
import { ApiError, sendJson } from "../../api/client";
import type { LiteralSecret } from "../../requests/types";

function suggestName(path: string, field: string): string {
  const collection = path.split("/")[0] ?? "api";
  const tail = field.replace(/^auth\.|^variables\.|^url\./, "").replace(/\[\d+\]$/, "");
  return `${collection}_${tail}`
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .slice(0, 64);
}

/** Move a credential written out in a request file into the secret store. */
export function MoveSecretDialog({
  open,
  onOpenChange,
  path,
  literal,
  host,
  onMoved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  path: string;
  literal: LiteralSecret | null;
  /** The request's host, to suggest as the first allowed host. */
  host: string;
  onMoved: () => Promise<void>;
}) {
  const [name, setName] = useState("");
  const [hosts, setHosts] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open && literal) {
      setName(suggestName(path, literal.field));
      setHosts(host);
      setError(null);
    }
  }, [open, literal, path, host]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!literal) return;
    setBusy(true);
    setError(null);
    try {
      await sendJson("POST", "/api/requests/move-secret", {
        request: path,
        field: literal.field,
        name: name.trim(),
        hosts: hosts
          .split(/[\s,]+/)
          .map((h) => h.trim())
          .filter(Boolean),
      });
      await onMoved();
      toast.success(`Moved to the secret store as ${name.trim()}`);
      onOpenChange(false);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(30rem,calc(100vw-2rem))]">
        <form onSubmit={submit} className="flex min-h-0 flex-col">
          <DialogHeader>
            <DialogTitle>Move to the secret store</DialogTitle>
            <DialogDescription>
              {literal?.label
                ? `${literal.label[0]?.toUpperCase()}${literal.label.slice(1)}`
                : "This value"}{" "}
              is written out in the request file. Stelle puts it in the secret store and writes a
              reference in its place.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="flex flex-col gap-3">
            <Field label="Secret name" htmlFor="move-name">
              <Input id="move-name" value={name} onChange={(e) => setName(e.target.value)} />
            </Field>
            <Field
              label="Hosts it may be sent to"
              htmlFor="move-hosts"
              hint="Separate them with spaces or commas. Use *.example.com for subdomains."
            >
              <Input id="move-hosts" value={hosts} onChange={(e) => setHosts(e.target.value)} />
            </Field>
          </DialogBody>
          <DialogFooter>
            {error ? (
              <p className="mr-auto max-w-[40ch] text-danger text-xs" role="alert">
                {error}
              </p>
            ) : null}
            <Button
              type="submit"
              variant="primary"
              disabled={busy || !name.trim() || !hosts.trim()}
            >
              Move
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
