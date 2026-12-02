import {
  Button,
  Checkbox,
  cn,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Field,
  formatBytes,
  Input,
  Label,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  toast,
} from "@stelle/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useMemo, useState } from "react";
import { ApiError, callAction, getJson, sendJson } from "../../api/client";
import type { AttachDatabaseOut, DataFile, DataFiles, ImportFileOut } from "../../api/types";
import { useInspector } from "../../data/inspector";
import { SOURCES_KEY } from "./useSchema";

/** A source name DuckDB and sources.yaml accept, made from a file name. */
export function nameFromPath(path: string): string {
  const base = path.split("/").pop() ?? path;
  const stem = base.replace(/\.[^.]+$/, "");
  let name = stem
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, "_")
    .replace(/^_+|_+$/g, "");
  if (!name || /^\d/.test(name)) name = `t_${name}`;
  return name.slice(0, 63);
}

const NAME_RULE = /^[A-Za-z_][A-Za-z0-9_]{0,62}$/;

type Mode = "default" | "link" | "import";

function ErrorLine({ error }: { error: ApiError | null }) {
  if (!error) return null;
  return (
    <p className="mr-auto max-w-[44ch] text-danger text-xs" role="alert">
      {error.message}
    </p>
  );
}

function FileForm({ onDone }: { onDone: (names: string[], profiled?: string) => void }) {
  const files = useQuery({
    queryKey: ["workspace", "files"],
    queryFn: ({ signal }) => getJson<DataFiles>("/api/workspace/files", signal),
  });
  const [filter, setFilter] = useState("");
  const [picked, setPicked] = useState<DataFile | null>(null);
  const [name, setName] = useState("");
  const [mode, setMode] = useState<Mode>("default");
  const [sheet, setSheet] = useState("");
  const [skipBad, setSkipBad] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const shown = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    const list = files.data?.files ?? [];
    return needle ? list.filter((f) => f.path.toLowerCase().includes(needle)) : list;
  }, [files.data, filter]);

  const pick = (file: DataFile) => {
    setPicked(file);
    setName(nameFromPath(file.path));
    setError(null);
  };

  const nameOk = NAME_RULE.test(name);
  const isSqlite = picked?.kind === "sqlite";

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!picked || !nameOk) return;
    setBusy(true);
    setError(null);
    try {
      if (isSqlite) {
        const out = await callAction<AttachDatabaseOut>("data_attach_database", {
          name,
          kind: "sqlite",
          path: picked.path,
        });
        onDone([out.name]);
      } else {
        const out = await callAction<ImportFileOut>("data_import_file", {
          path: picked.path,
          name: picked.kind === "excel" && !sheet ? undefined : name,
          mode: mode === "default" ? undefined : mode,
          sheet: picked.kind === "excel" && sheet ? sheet : undefined,
          skip_bad_rows: picked.kind === "csv" || picked.kind === "tsv" ? skipBad : undefined,
        });
        // The import starts a profile of each new source. Show the first one's.
        onDone(
          out.sources.map((s) => s.name),
          out.sources.find((s) => s.profile_job_id)?.name,
        );
      }
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError("internal_error", String(e), 0));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="flex min-h-0 flex-col">
      <DialogBody className="flex flex-col gap-3">
        <Field label="Files in this workspace" htmlFor="file-filter">
          <Input
            id="file-filter"
            placeholder="Filter by path"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
        </Field>
        <div
          role="listbox"
          aria-label="Data files"
          className="h-44 overflow-auto rounded-sm border border-line bg-surface"
        >
          {files.isPending ? (
            <p className="p-2 text-muted text-sm">Looking for data files.</p>
          ) : files.error ? (
            <p className="p-2 text-danger text-sm">{files.error.message}</p>
          ) : shown.length === 0 ? (
            <p className="p-2 text-muted text-sm">
              {files.data?.files.length
                ? "No file matches the filter."
                : "No data files here. Copy CSV, Excel, Parquet, JSON or SQLite files into the workspace folder."}
            </p>
          ) : (
            shown.map((file) => (
              <button
                key={file.path}
                type="button"
                role="option"
                aria-selected={picked?.path === file.path}
                onClick={() => pick(file)}
                className={cn(
                  "flex h-7 w-full items-center gap-2 px-2 text-left text-sm hover:bg-sunken",
                  picked?.path === file.path && "bg-accent-soft hover:bg-accent-soft",
                )}
              >
                <span className="min-w-0 flex-1 truncate">{file.path}</span>
                <span className="w-14 shrink-0 text-faint text-xs">{file.kind}</span>
                <span className="tabular w-16 shrink-0 text-right text-faint text-xs">
                  {formatBytes(file.size)}
                </span>
              </button>
            ))
          )}
        </div>
        {files.data?.truncated ? (
          <p className="text-faint text-xs">
            Showing the first 2,000 files. Filter to find others.
          </p>
        ) : null}
        {picked ? (
          <div className="grid grid-cols-2 gap-3">
            <Field
              label={isSqlite ? "Name in SQL" : "Source name"}
              htmlFor="source-name"
              error={nameOk ? null : "Use letters, digits and underscores, starting with a letter."}
              hint={
                picked.kind === "excel" && !sheet ? "Each sheet becomes its own source." : undefined
              }
            >
              <Input
                id="source-name"
                value={name}
                aria-invalid={!nameOk}
                onChange={(e) => setName(e.target.value)}
              />
            </Field>
            {isSqlite ? null : (
              <Field label="Load" htmlFor="source-mode">
                <Select value={mode} onValueChange={(v) => setMode(v as Mode)}>
                  <SelectTrigger id="source-mode">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="default">Stelle decides by size</SelectItem>
                    <SelectItem value="link">Link: query the file in place</SelectItem>
                    <SelectItem value="import">Import: copy into the workspace</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
            )}
            {picked.kind === "excel" ? (
              <Field label="Sheet" htmlFor="source-sheet" hint="Leave empty for every sheet.">
                <Input id="source-sheet" value={sheet} onChange={(e) => setSheet(e.target.value)} />
              </Field>
            ) : null}
            {picked.kind === "csv" || picked.kind === "tsv" ? (
              <div className="col-span-2 flex items-center gap-2">
                <Checkbox
                  id="skip-bad"
                  checked={skipBad}
                  onCheckedChange={(v) => setSkipBad(v === true)}
                />
                <Label htmlFor="skip-bad" className="font-normal text-fg text-sm">
                  Load the file even if some rows can't be read, and list them
                </Label>
              </div>
            ) : null}
          </div>
        ) : null}
      </DialogBody>
      <DialogFooter>
        <ErrorLine error={error} />
        <Button type="submit" variant="primary" disabled={!picked || !nameOk || busy}>
          {busy ? "Adding" : isSqlite ? "Attach database" : "Add source"}
        </Button>
      </DialogFooter>
    </form>
  );
}

type DbKind = "postgres" | "mysql";
const DEFAULT_PORT: Record<DbKind, string> = { postgres: "5432", mysql: "3306" };
const NEW_SECRET = "__new__";

function DatabaseForm({ onDone }: { onDone: (names: string[]) => void }) {
  const secrets = useQuery({
    queryKey: ["secrets"],
    queryFn: ({ signal }) => getJson<{ names: string[] }>("/api/secrets", signal),
  });
  const [kind, setKind] = useState<DbKind>("postgres");
  const [name, setName] = useState("");
  const [host, setHost] = useState("localhost");
  const [port, setPort] = useState(DEFAULT_PORT.postgres);
  const [database, setDatabase] = useState("");
  const [user, setUser] = useState("");
  const [secretChoice, setSecretChoice] = useState(NEW_SECRET);
  const [password, setPassword] = useState("");
  const [secretName, setSecretName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const nameOk = NAME_RULE.test(name);
  const newSecret = secretChoice === NEW_SECRET;
  const secretToSave = secretName || (name ? `${name}_password` : "");
  const portNumber = Number(port);
  const ready =
    nameOk && host.trim() && database.trim() && user.trim() && Number.isInteger(portNumber);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      let reference: string | undefined;
      if (newSecret && password) {
        // The password goes to the secret store and nowhere else. The action gets its name.
        const saved = await sendJson<{ reference: string }>(
          "PUT",
          `/api/secrets/${encodeURIComponent(secretToSave)}`,
          { value: password },
        );
        reference = saved.reference;
        setPassword("");
      } else if (!newSecret) {
        reference = `secret:${secretChoice}`;
      }
      const out = await callAction<AttachDatabaseOut>("data_attach_database", {
        name,
        kind,
        host: host.trim(),
        port: portNumber,
        database: database.trim(),
        user: user.trim(),
        password: reference,
      });
      onDone([out.name]);
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError("internal_error", String(e), 0));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="flex min-h-0 flex-col" autoComplete="off">
      <DialogBody className="grid grid-cols-6 gap-3">
        <Field label="Database" htmlFor="db-kind" className="col-span-2">
          <Select
            value={kind}
            onValueChange={(v) => {
              const next = v as DbKind;
              if (port === DEFAULT_PORT[kind]) setPort(DEFAULT_PORT[next]);
              setKind(next);
            }}
          >
            <SelectTrigger id="db-kind">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="postgres">PostgreSQL</SelectItem>
              <SelectItem value="mysql">MySQL</SelectItem>
            </SelectContent>
          </Select>
        </Field>
        <Field
          label="Name in SQL"
          htmlFor="db-name"
          className="col-span-4"
          error={
            name && !nameOk ? "Use letters, digits and underscores, starting with a letter." : null
          }
        >
          <Input
            id="db-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="crm"
          />
        </Field>
        <Field label="Host" htmlFor="db-host" className="col-span-4">
          <Input id="db-host" value={host} onChange={(e) => setHost(e.target.value)} />
        </Field>
        <Field label="Port" htmlFor="db-port" className="col-span-2">
          <Input
            id="db-port"
            inputMode="numeric"
            value={port}
            onChange={(e) => setPort(e.target.value)}
          />
        </Field>
        <Field label="Database name" htmlFor="db-database" className="col-span-3">
          <Input id="db-database" value={database} onChange={(e) => setDatabase(e.target.value)} />
        </Field>
        <Field label="User" htmlFor="db-user" className="col-span-3">
          <Input id="db-user" value={user} onChange={(e) => setUser(e.target.value)} />
        </Field>
        <Field label="Password from" htmlFor="db-secret" className="col-span-3">
          <Select value={secretChoice} onValueChange={setSecretChoice}>
            <SelectTrigger id="db-secret">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={NEW_SECRET}>A new secret</SelectItem>
              {(secrets.data?.names ?? []).map((n) => (
                <SelectItem key={n} value={n}>
                  Saved secret {n}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        {newSecret ? (
          <Field
            label="Secret name"
            htmlFor="db-secret-name"
            className="col-span-3"
            hint="Saved to the secret store. sources.yaml gets only this name."
          >
            <Input
              id="db-secret-name"
              value={secretName}
              placeholder={secretToSave || "crm_password"}
              onChange={(e) => setSecretName(e.target.value)}
            />
          </Field>
        ) : null}
        {newSecret ? (
          <Field label="Password" htmlFor="db-password" className="col-span-6">
            <Input
              id="db-password"
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </Field>
        ) : null}
      </DialogBody>
      <DialogFooter>
        <ErrorLine error={error} />
        <Button type="submit" variant="primary" disabled={!ready || busy}>
          {busy ? "Connecting" : "Attach database"}
        </Button>
      </DialogFooter>
    </form>
  );
}

export function AddSourceDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const queryClient = useQueryClient();
  const done = (names: string[], profiled?: string) => {
    void queryClient.invalidateQueries({ queryKey: SOURCES_KEY });
    if (profiled) useInspector.getState().showProfile(profiled);
    toast.success(names.length === 1 ? `Added ${names[0]}` : `Added ${names.length} sources`, {
      description: names.length > 1 ? names.join(", ") : undefined,
    });
    onOpenChange(false);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(40rem,calc(100vw-2rem))]">
        <DialogHeader>
          <DialogTitle>Add source</DialogTitle>
          <DialogDescription>
            Link or import a file from this workspace, or attach a database read-only.
          </DialogDescription>
        </DialogHeader>
        <Tabs defaultValue="file" className="flex min-h-0 flex-col">
          <TabsList className="px-4">
            <TabsTrigger value="file">File</TabsTrigger>
            <TabsTrigger value="database">Database</TabsTrigger>
          </TabsList>
          <TabsContent value="file" className="flex min-h-0 flex-col">
            <FileForm onDone={done} />
          </TabsContent>
          <TabsContent value="database" className="flex min-h-0 flex-col">
            <DatabaseForm onDone={done} />
          </TabsContent>
        </Tabs>
      </DialogContent>
    </Dialog>
  );
}
