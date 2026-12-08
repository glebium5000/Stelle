import {
  Button,
  cn,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Field,
  Input,
  Plus,
  Trash2,
  toast,
} from "@stelle/ui";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { ApiError, callAction } from "../../api/client";
import {
  keys,
  setSecretHosts,
  setSecretValue,
  useEnvironments,
  useSecretHosts,
  useSecretNames,
} from "../../requests/queries";
import type { Row, TreeChange } from "../../requests/types";
import { ConfirmDialog } from "./dialogs";
import { RowsTable } from "./RowsTable";

const SECRET_NAME = "[A-Za-z0-9_.-]+";

/** Secret names a value refers to, as `secret:<name>` or `{{secret:<name>}}`. */
export function secretsIn(text: string): string[] {
  const names = new Set<string>();
  const whole = new RegExp(`^\\s*secret:(${SECRET_NAME})\\s*$`).exec(text);
  if (whole?.[1]) names.add(whole[1]);
  for (const m of text.matchAll(new RegExp(`\\{\\{\\s*secret:(${SECRET_NAME})\\s*\\}\\}`, "g"))) {
    if (m[1]) names.add(m[1]);
  }
  return [...names];
}

function message(e: unknown): string {
  return e instanceof ApiError || e instanceof Error ? e.message : String(e);
}

/** One secret: whether it has a value, a field to set one, and the hosts it may go to. */
function SecretRow({
  name,
  isSet,
  hosts,
  onSaved,
}: {
  name: string;
  isSet: boolean;
  hosts: string[];
  onSaved: () => Promise<void>;
}) {
  const [value, setValue] = useState("");
  const [hostText, setHostText] = useState(hosts.join(", "));
  const [busy, setBusy] = useState(false);
  useEffect(() => setHostText(hosts.join(", ")), [hosts]);

  const save = async () => {
    setBusy(true);
    try {
      if (value) await setSecretValue(name, value);
      const list = hostText
        .split(/[\s,]+/)
        .map((h) => h.trim())
        .filter(Boolean);
      if (list.join(",") !== hosts.join(",")) await setSecretHosts(name, list);
      setValue("");
      await onSaved();
      toast.success(`Saved ${name}`);
    } catch (e) {
      toast.error(message(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid grid-cols-[10rem_1fr_1fr_auto] items-center gap-2 border-line border-b py-1.5">
      <div className="min-w-0">
        <code className="block truncate font-mono text-sm">{name}</code>
        <span className={cn("text-xs", isSet ? "text-success" : "text-warning")}>
          {isSet ? "Has a value" : "No value yet"}
        </span>
      </div>
      <Input
        type="password"
        aria-label={`New value for ${name}`}
        placeholder={isSet ? "Replace the value" : "Value"}
        autoComplete="off"
        value={value}
        onChange={(e) => setValue(e.target.value)}
      />
      <Input
        aria-label={`Hosts ${name} may be sent to`}
        placeholder="api.example.com, *.example.com"
        className="font-mono"
        value={hostText}
        onChange={(e) => setHostText(e.target.value)}
      />
      <Button size="sm" onClick={() => void save()} disabled={busy}>
        Save
      </Button>
    </div>
  );
}

/** Edit a collection's environments: their variables, and the secrets they use. */
export function EnvironmentDialog({
  open,
  onOpenChange,
  collection,
  initial,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  collection: string;
  initial: string | null;
}) {
  const client = useQueryClient();
  const environments = useEnvironments(open ? collection : null);
  const secretNames = useSecretNames();
  const secretHosts = useSecretHosts();
  const [selected, setSelected] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [title, setTitle] = useState("");
  const [rows, setRows] = useState<Row[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);

  const list = environments.data?.environments ?? [];

  const pick = (env: string | null) => {
    const found = list.find((e) => e.name === env);
    setSelected(found ? found.name : null);
    setName(found?.name ?? "");
    setTitle(found?.title ?? "");
    setRows(Object.entries(found?.variables ?? {}).map(([n, value]) => ({ name: n, value })));
    setError(null);
  };

  // Pick the starting environment once the list has loaded.
  // biome-ignore lint/correctness/useExhaustiveDependencies: only when the dialog opens or the list arrives
  useEffect(() => {
    if (open && environments.data) pick(initial ?? list[0]?.name ?? null);
  }, [open, environments.data]);

  const secrets = useMemo(
    () => [...new Set(rows.flatMap((r) => secretsIn(r.value)))].sort(),
    [rows],
  );
  const known = new Set(secretNames.data?.names ?? []);
  const hosts = secretHosts.data?.hosts ?? {};

  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const variables = Object.fromEntries(
        rows.filter((r) => r.name.trim()).map((r) => [r.name.trim(), r.value]),
      );
      const out = await callAction<TreeChange>("api_save_environment", {
        collection,
        name: selected ?? name.trim(),
        title: title.trim() || null,
        variables,
        rename_to: selected && name.trim() !== selected ? name.trim() : null,
      });
      await client.invalidateQueries({ queryKey: ["api"] });
      const saved = out.path.split("/").pop() ?? name.trim();
      setSelected(saved);
      toast.success(`Saved the ${saved} environment`);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(56rem,calc(100vw-2rem))]">
        <DialogHeader>
          <DialogTitle>Environments in {collection}</DialogTitle>
          <DialogDescription>
            An environment's variables fill {"{{names}}"} in requests. Write a credential as
            secret:name so the file holds only the name.
          </DialogDescription>
        </DialogHeader>
        <DialogBody className="grid min-h-[22rem] grid-cols-[11rem_1fr] gap-4">
          <nav
            aria-label="Environments"
            className="flex flex-col gap-0.5 border-line border-r pr-3"
          >
            {list.map((env) => (
              <button
                key={env.name}
                type="button"
                aria-current={selected === env.name ? "true" : undefined}
                className={cn(
                  "truncate rounded-xs px-2 py-1 text-left text-sm",
                  selected === env.name ? "bg-accent-soft text-accent" : "hover:bg-sunken",
                )}
                onClick={() => pick(env.name)}
              >
                {env.title || env.name}
                {env.error ? (
                  <span className="block text-danger text-xs">Can't be read</span>
                ) : null}
              </button>
            ))}
            <Button size="sm" variant="ghost" className="justify-start" onClick={() => pick(null)}>
              <Plus aria-hidden />
              New environment
            </Button>
          </nav>
          <div className="flex min-w-0 flex-col gap-3">
            <div className="flex gap-3">
              <Field label="File name" htmlFor="env-name" hint="Letters, digits, - and _.">
                <Input
                  id="env-name"
                  className="w-48 font-mono"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </Field>
              <Field label="Title" htmlFor="env-title">
                <Input
                  id="env-title"
                  className="w-64"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </Field>
            </div>
            <div className="max-h-64 overflow-auto rounded-xs border border-line">
              <RowsTable
                label="Environment variables"
                rows={rows}
                canDisable={false}
                onChange={setRows}
              />
            </div>
            {secrets.length ? (
              <section aria-label="Secrets this environment uses" className="flex flex-col">
                <h3 className="font-medium text-sm">Secrets it uses</h3>
                <p className="mb-1 text-muted text-xs">
                  Values go to the secret store, never the file. Stelle sends a secret only to the
                  hosts listed for it.
                </p>
                {secrets.map((s) => (
                  <SecretRow
                    key={s}
                    name={s}
                    isSet={known.has(s)}
                    hosts={hosts[s] ?? []}
                    onSaved={async () => {
                      await client.invalidateQueries({ queryKey: keys.secrets });
                      await client.invalidateQueries({ queryKey: keys.hosts });
                    }}
                  />
                ))}
              </section>
            ) : null}
          </div>
        </DialogBody>
        <DialogFooter>
          {error ? (
            <p className="mr-auto max-w-[50ch] text-danger text-xs" role="alert">
              {error}
            </p>
          ) : null}
          {selected ? (
            <Button variant="ghost" className="mr-auto" onClick={() => setDeleting(true)}>
              <Trash2 aria-hidden />
              Delete
            </Button>
          ) : null}
          <Button variant="primary" onClick={() => void save()} disabled={busy || !name.trim()}>
            {selected ? "Save" : "Create"}
          </Button>
        </DialogFooter>
      </DialogContent>
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={`Delete the ${selected ?? ""} environment?`}
        description="Stelle deletes its file. Secrets it refers to stay in the secret store."
        confirmLabel="Delete"
        onConfirm={async () => {
          await callAction("api_delete_environment", { collection, name: selected });
          await client.invalidateQueries({ queryKey: ["api"] });
          pick(null);
        }}
      />
    </Dialog>
  );
}
