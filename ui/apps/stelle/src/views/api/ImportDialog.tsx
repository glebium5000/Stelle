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
  toast,
  Upload,
} from "@stelle/ui";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { ApiError, callAction, putFile } from "../../api/client";
import { useCollections } from "../../requests/queries";
import type { ImportReport } from "../../requests/types";

type Source = "file" | "path" | "curl";
const NEW = "__new__";

function message(e: unknown): string {
  return e instanceof ApiError || e instanceof Error ? e.message : String(e);
}

function ReportView({ report }: { report: ImportReport }) {
  return (
    <div className="flex flex-col gap-2 text-sm">
      <p>
        {report.format} into{" "}
        <strong className="font-medium">
          {report.new_collection ? `a new collection, ${report.collection}` : report.collection}
        </strong>
        : {report.requests.length} request{report.requests.length === 1 ? "" : "s"}
        {report.folders.length ? `, ${report.folders.length} folders` : ""}
        {report.environments.length ? `, ${report.environments.length} environments` : ""}.
      </p>
      <ul
        className="max-h-40 overflow-auto rounded-xs border border-line p-2 font-mono text-xs"
        aria-label="Requests it will create"
      >
        {report.requests.map((r) => (
          <li key={r}>{r}</li>
        ))}
      </ul>
      {report.credentials.length ? (
        <div>
          <p className="text-warning text-xs">
            The source held {report.credentials.length} credential
            {report.credentials.length === 1 ? "" : "s"}. Stelle writes a reference instead of each
            one. Put the values in the secret store from the collection's environments.
          </p>
          <ul className="mt-1 font-mono text-xs">
            {report.credentials.map((c) => (
              <li key={c.name}>
                secret:{c.name} <span className="text-faint">({c.where.join(", ")})</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {report.skipped.length ? (
        <details>
          <summary className="cursor-pointer text-muted text-xs">
            {report.skipped.length} thing{report.skipped.length === 1 ? "" : "s"} left out
          </summary>
          <ul className="mt-1 text-xs">
            {report.skipped.map((s) => (
              <li key={`${s.where}-${s.what}`}>
                <span className="font-mono">{s.where}</span> {s.what}: {s.reason}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

/** Bring in a Postman, Bruno, Insomnia or OpenAPI file, or a curl command. Preview first. */
export function ImportDialog({
  open,
  onOpenChange,
  into,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  into: string | null;
}) {
  const client = useQueryClient();
  const collections = useCollections();
  const fileInput = useRef<HTMLInputElement>(null);
  const [source, setSource] = useState<Source>("file");
  const [file, setFile] = useState<File | null>(null);
  const [path, setPath] = useState("");
  const [curl, setCurl] = useState("");
  const [target, setTarget] = useState(NEW);
  const [name, setName] = useState("");
  const [report, setReport] = useState<ImportReport | null>(null);
  const [args, setArgs] = useState<object | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setTarget(into ?? NEW);
    setReport(null);
    setArgs(null);
    setError(null);
  }, [open, into]);

  // Anything changed after a preview needs a new preview.
  // biome-ignore lint/correctness/useExhaustiveDependencies: these are the inputs a preview depends on
  useEffect(() => {
    setReport(null);
    setArgs(null);
  }, [source, file, path, curl, target, name]);

  const preview = async () => {
    setBusy(true);
    setError(null);
    try {
      let base: Record<string, unknown>;
      if (source === "curl") base = { curl };
      else if (source === "path") base = { path: path.trim() };
      else {
        if (!file) return;
        const uploaded = await putFile<{ path: string }>(
          `/api/imports/${encodeURIComponent(file.name)}`,
          file,
        );
        base = { path: uploaded.path };
      }
      const full = {
        ...base,
        into: target === NEW ? null : target,
        name: target === NEW && name.trim() ? name.trim() : null,
      };
      const out = await callAction<ImportReport>("api_import_preview", full);
      setReport(out);
      setArgs(full);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  const run = async () => {
    if (!args || !report) return;
    setBusy(true);
    setError(null);
    try {
      const out = await callAction<ImportReport>("api_import", {
        ...args,
        creates: report.requests,
      });
      await client.invalidateQueries({ queryKey: ["api"] });
      toast.success(
        `Imported ${out.requests.length} request${out.requests.length === 1 ? "" : "s"} into ${out.collection}`,
      );
      onOpenChange(false);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  const ready =
    source === "file" ? file !== null : source === "path" ? path.trim() !== "" : curl.trim() !== "";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(40rem,calc(100vw-2rem))]">
        <DialogHeader>
          <DialogTitle>Import requests</DialogTitle>
          <DialogDescription>
            From Postman, Bruno, Insomnia, OpenAPI or a curl command. You see what comes in before
            anything is written.
          </DialogDescription>
        </DialogHeader>
        <DialogBody className="flex flex-col gap-3">
          <div className="flex gap-1" role="radiogroup" aria-label="Import from">
            {(
              [
                ["file", "A file on this computer"],
                ["path", "A path in the workspace"],
                ["curl", "A curl command"],
              ] as const
            ).map(([value, label]) => (
              <Button
                key={value}
                size="sm"
                role="radio"
                aria-checked={source === value}
                variant={source === value ? "secondary" : "ghost"}
                onClick={() => setSource(value)}
              >
                {label}
              </Button>
            ))}
          </div>
          {source === "file" ? (
            <div className="flex items-center gap-2">
              <input
                ref={fileInput}
                type="file"
                className="hidden"
                accept=".json,.yaml,.yml,.txt,.sh,.curl"
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              />
              <Button size="sm" onClick={() => fileInput.current?.click()}>
                <Upload aria-hidden />
                Choose a file
              </Button>
              <span className="truncate text-muted text-sm">
                {file ? file.name : "Nothing chosen. It's copied into imports/ in the workspace."}
              </span>
            </div>
          ) : null}
          {source === "path" ? (
            <Field
              label="Path"
              htmlFor="import-path"
              hint="Relative to the workspace. For Bruno, the folder that holds bruno.json."
            >
              <Input
                id="import-path"
                className="font-mono"
                value={path}
                onChange={(e) => setPath(e.target.value)}
              />
            </Field>
          ) : null}
          {source === "curl" ? (
            <Field label="curl command" htmlFor="import-curl">
              <textarea
                id="import-curl"
                rows={5}
                spellCheck={false}
                className="w-full rounded-xs border border-line bg-canvas p-2 font-mono text-xs outline-none focus:border-accent"
                value={curl}
                onChange={(e) => setCurl(e.target.value)}
              />
            </Field>
          ) : null}
          <div className="flex gap-3">
            <Field label="Into" htmlFor="import-into">
              <Select value={target} onValueChange={setTarget}>
                <SelectTrigger id="import-into" className="w-56">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NEW}>A new collection</SelectItem>
                  {(collections.data?.collections ?? []).map((c) => (
                    <SelectItem key={c.name} value={c.name}>
                      {c.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            {target === NEW ? (
              <Field label="Name" htmlFor="import-name" hint="Empty takes the source's name.">
                <Input
                  id="import-name"
                  className="w-56"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </Field>
            ) : null}
          </div>
          {report ? <ReportView report={report} /> : null}
        </DialogBody>
        <DialogFooter>
          {error ? (
            <p className="mr-auto max-w-[50ch] text-danger text-xs" role="alert">
              {error}
            </p>
          ) : null}
          {report ? (
            <Button
              variant="primary"
              onClick={() => void run()}
              disabled={busy || !report.requests.length}
            >
              Import {report.requests.length}
            </Button>
          ) : (
            <Button variant="primary" onClick={() => void preview()} disabled={busy || !ready}>
              Preview
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
