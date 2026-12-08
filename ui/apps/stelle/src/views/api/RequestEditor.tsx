import {
  Button,
  cn,
  KeyRound,
  LoaderCircle,
  Save,
  Send,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Tooltip,
  toast,
} from "@stelle/ui";
import { useQueryClient } from "@tanstack/react-query";
import { type KeyboardEvent, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, callAction } from "../../api/client";
import { METHODS, maskedFields, methodTone } from "../../requests/draft";
import { keys, readRequest, useCollections, useEnvironments } from "../../requests/queries";
import { isDirty, type RequestTab, useRequests } from "../../requests/store";
import type { LiteralSecret, RequestDef, Row, SaveRequestOut } from "../../requests/types";
import { composeUrl, fromBar, variablesIn } from "../../requests/url";
import { AuthEditor } from "./AuthEditor";
import { BodyEditor } from "./BodyEditor";
import { freeName, slug } from "./CollectionsPanel";
import { MoveSecretDialog } from "./MoveSecretDialog";
import { RowsTable } from "./RowsTable";
import { SaveAsDialog } from "./SaveAsDialog";
import { SettingsEditor } from "./SettingsEditor";

function hostOf(url: string): string {
  try {
    return new URL(url.replace(/\{\{[^}]*\}\}/g, "x")).host;
  } catch {
    return "";
  }
}

function count(rows: readonly Row[]): string {
  const n = rows.filter((r) => r.enabled !== false && r.name).length;
  return n ? ` (${n})` : "";
}

/** The URL with `{{variables}}` coloured: a styled copy sits under a transparent input. */
function UrlBar({ value, onChange }: { value: string; onChange: (text: string) => void }) {
  const mirror = useRef<HTMLDivElement>(null);
  const sync = (input: HTMLInputElement) => {
    if (mirror.current) mirror.current.scrollLeft = input.scrollLeft;
  };
  const parts = value.split(/(\{\{[^{}]*\}\})/);
  return (
    <div className="relative h-8 min-w-0 flex-1 rounded-xs bg-canvas">
      <div
        ref={mirror}
        aria-hidden
        className="pointer-events-none absolute inset-0 flex items-center overflow-hidden whitespace-pre border border-transparent px-2 font-mono text-sm"
      >
        {parts.map((part, i) =>
          part.startsWith("{{") ? (
            <span
              // biome-ignore lint/suspicious/noArrayIndexKey: parts of one string, in order
              key={i}
              className={cn(
                "rounded-xs",
                part.includes("secret:")
                  ? "bg-warning-soft text-warning"
                  : "bg-accent-soft text-accent",
              )}
            >
              {part}
            </span>
          ) : (
            // biome-ignore lint/suspicious/noArrayIndexKey: parts of one string, in order
            <span key={i}>{part}</span>
          ),
        )}
        <span className="pr-2" />
      </div>
      <input
        aria-label="URL"
        className="absolute inset-0 h-full w-full rounded-xs border border-line bg-transparent px-2 font-mono text-sm text-transparent caret-fg outline-none placeholder:text-faint focus:border-accent"
        value={value}
        placeholder="https://api.example.com/items or {{base_url}}/items"
        spellCheck={false}
        onChange={(e) => {
          onChange(e.target.value);
          sync(e.target);
        }}
        onScroll={(e) => sync(e.currentTarget)}
        onKeyUp={(e) => sync(e.currentTarget)}
        onClick={(e) => sync(e.currentTarget)}
        onSelect={(e) => sync(e.currentTarget)}
      />
    </div>
  );
}

/** Save a tab: to its file, or under a new name when it has none. */
export async function saveTab(
  tab: RequestTab,
  path: string,
  refresh: () => Promise<void>,
): Promise<SaveRequestOut> {
  const out = await callAction<SaveRequestOut>("api_save_request", {
    request: path,
    definition: tab.draft,
  });
  const environment = useRequests.getState().environments[out.path.split("/")[0] ?? ""] ?? null;
  const read = await readRequest(out.path, environment);
  useRequests.getState().markSaved(tab.key, out.path, read.definition, read.written_out);
  await refresh();
  return out;
}

export function RequestEditor({
  tab,
  environment,
  onSend,
  onCancel,
}: {
  tab: RequestTab;
  environment: string | null;
  onSend: () => void;
  onCancel: () => void;
}) {
  const update = useRequests((s) => s.update);
  const collections = useCollections();
  const client = useQueryClient();
  const [inner, setInner] = useState("params");
  const [moving, setMoving] = useState<LiteralSecret | null>(null);
  const [savingAs, setSavingAs] = useState(false);
  const [saving, setSaving] = useState(false);

  const draft = tab.draft;
  const dirty = isDirty(tab);
  const sending = tab.sendingId !== null;
  const masked = useMemo(
    () => maskedFields(tab.writtenOut, draft, tab.saved),
    [tab.writtenOut, draft, tab.saved],
  );
  const bar = composeUrl(draft.url, draft.query);
  const used = useMemo(() => {
    const texts = [bar, ...draft.headers.map((h) => `${h.name} ${h.value}`)];
    if (draft.body.type === "json" || draft.body.type === "text") texts.push(draft.body.content);
    return [...new Set(texts.flatMap(variablesIn))];
  }, [bar, draft.headers, draft.body]);

  const envList = useEnvironments(tab.collection);
  const envVars = envList.data?.environments.find((e) => e.name === environment)?.variables ?? {};
  /** Where a variable's value comes from, for its hover text. Secrets never show a value. */
  const whereFrom = (name: string): string => {
    if (name.startsWith("secret:")) return "A secret. Its value stays in the secret store.";
    const show = (value: string) =>
      /secret:/.test(value) ? "a secret reference" : value === "" ? "an empty value" : value;
    if (name in draft.variables)
      return `This request sets it: ${show(draft.variables[name] ?? "")}`;
    if (environment && name in envVars)
      return `${environment} sets it: ${show(envVars[name] ?? "")}`;
    return environment
      ? `Not in this request or ${environment}. The collection may set it.`
      : "Not in this request. The collection may set it, or pick an environment.";
  };

  const change = (fn: (d: RequestDef) => RequestDef) => update(tab.key, fn);
  const refresh = async () => {
    await client.invalidateQueries({ queryKey: keys.collections });
  };

  const save = async () => {
    if (!tab.path) {
      setSavingAs(true);
      return;
    }
    if (!dirty) return;
    setSaving(true);
    try {
      await saveTab(tab, tab.path, refresh);
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  // The palette's "save" command reaches the open editor through this event.
  const saveRef = useRef(save);
  saveRef.current = save;
  useEffect(() => {
    const onSave = () => void saveRef.current();
    document.addEventListener("stelle:api-save", onSave);
    return () => document.removeEventListener("stelle:api-save", onSave);
  }, []);

  const moveSecret = (field: string) => {
    if (!tab.path || dirty) {
      toast.error("Save the request first. Moving a value changes the saved file.");
      return;
    }
    const literal = tab.writtenOut.find((w) => w.field === field) ?? null;
    if (literal) setMoving(literal);
  };

  const rowExtra = (list: "headers" | "query" | "body.fields") => (index: number) => {
    const field = `${list}[${index}]`;
    if (!masked.has(field)) return null;
    return (
      <Button
        variant="ghost"
        size="icon-sm"
        aria-label="Move to the secret store"
        title="Move to the secret store"
        onClick={() => moveSecret(field)}
      >
        <KeyRound aria-hidden />
      </Button>
    );
  };

  // Ctrl or Cmd with S saves and with Enter sends, even inside a code editor.
  const onKeyDownCapture = (event: KeyboardEvent) => {
    if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey) return;
    if (event.code === "KeyS") {
      event.preventDefault();
      event.stopPropagation();
      void save();
    } else if (event.code === "Enter") {
      event.preventDefault();
      event.stopPropagation();
      if (!sending) onSend();
    }
  };

  const bodyCount =
    draft.body.type === "none" ? "" : draft.body.type === "form" ? count(draft.body.fields) : " •";
  const variableRows: Row[] = Object.entries(draft.variables).map(([name, value]) => ({
    name,
    value,
  }));

  return (
    <section
      aria-label="Request"
      className="flex h-full min-h-0 flex-col"
      onKeyDownCapture={onKeyDownCapture}
    >
      {tab.problem ? (
        <p
          className="border-line border-b bg-warning-soft px-3 py-1.5 text-warning text-sm"
          role="note"
        >
          {tab.problem}
        </p>
      ) : null}
      <div className="flex shrink-0 items-center gap-2 border-line border-b p-2">
        <input
          aria-label="Method"
          list="stelle-http-methods"
          spellCheck={false}
          className={cn(
            "h-8 w-28 rounded-xs border border-line bg-canvas px-2 font-mono font-semibold text-sm uppercase outline-none focus:border-accent",
            methodTone(draft.method),
          )}
          value={draft.method}
          onChange={(e) =>
            change((d) => ({
              ...d,
              method: e.target.value.toUpperCase().replace(/[^A-Z0-9_-]/g, ""),
            }))
          }
        />
        <datalist id="stelle-http-methods">
          {METHODS.map((m) => (
            <option key={m} value={m} />
          ))}
        </datalist>
        <UrlBar
          value={bar}
          onChange={(text) => {
            const next = fromBar(text, draft.query);
            change((d) => ({ ...d, url: next.url, query: next.query }));
          }}
        />
        {sending ? (
          <Button onClick={onCancel}>
            <LoaderCircle className="animate-spin" aria-hidden />
            Cancel
          </Button>
        ) : (
          <Button variant="primary" onClick={onSend} disabled={!draft.url.trim()}>
            <Send aria-hidden />
            Send
          </Button>
        )}
        <Button onClick={() => void save()} disabled={saving || (tab.path !== null && !dirty)}>
          <Save aria-hidden />
          {tab.path ? "Save" : "Save as"}
        </Button>
      </div>
      {used.length ? (
        <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-line border-b px-2 py-1 text-xs">
          <span className="text-faint">Uses</span>
          {used.map((name) => (
            <Tooltip key={name} content={whereFrom(name)} side="bottom">
              <button
                type="button"
                className="cursor-help rounded-xs bg-raised px-1 font-mono text-muted"
              >
                {`{{${name}}}`}
              </button>
            </Tooltip>
          ))}
          <span className="text-faint">
            {environment ? `from ${environment} and the collection` : "from the collection"}
          </span>
        </div>
      ) : null}
      <Tabs value={inner} onValueChange={setInner} className="flex min-h-0 flex-1 flex-col">
        <TabsList className="shrink-0 px-2">
          <TabsTrigger value="params">Params{count(draft.query)}</TabsTrigger>
          <TabsTrigger value="headers">Headers{count(draft.headers)}</TabsTrigger>
          <TabsTrigger value="body">Body{bodyCount}</TabsTrigger>
          <TabsTrigger value="auth">
            Auth{draft.auth.type === "inherit" || draft.auth.type === "none" ? "" : " •"}
          </TabsTrigger>
          <TabsTrigger value="variables">Variables{count(variableRows)}</TabsTrigger>
          <TabsTrigger value="settings">Settings</TabsTrigger>
        </TabsList>
        <TabsContent value="params" className="min-h-0 flex-1 overflow-auto">
          <RowsTable
            label="Query parameters"
            rows={draft.query}
            masked={(i) => masked.has(`query[${i}]`)}
            renderExtra={rowExtra("query")}
            onChange={(query) => change((d) => ({ ...d, query }))}
          />
        </TabsContent>
        <TabsContent value="headers" className="min-h-0 flex-1 overflow-auto">
          <RowsTable
            label="Headers"
            rows={draft.headers}
            masked={(i) => masked.has(`headers[${i}]`)}
            renderExtra={rowExtra("headers")}
            onChange={(headers) => change((d) => ({ ...d, headers }))}
          />
        </TabsContent>
        <TabsContent value="body" className="min-h-0 flex-1">
          <BodyEditor
            body={draft.body}
            masked={masked}
            onChange={(body) => change((d) => ({ ...d, body }))}
          />
        </TabsContent>
        <TabsContent value="auth" className="min-h-0 flex-1 overflow-auto">
          <AuthEditor
            auth={draft.auth}
            masked={masked}
            onMoveSecret={moveSecret}
            path={tab.path}
            environment={environment}
            dirty={dirty}
            onChange={(auth) => change((d) => ({ ...d, auth }))}
          />
        </TabsContent>
        <TabsContent value="variables" className="min-h-0 flex-1 overflow-auto">
          <p className="px-2 pt-2 text-muted text-xs">
            Variables here win over the environment and the collection for this request only.
          </p>
          <RowsTable
            label="Request variables"
            rows={variableRows}
            canDisable={false}
            onChange={(rows) =>
              change((d) => ({
                ...d,
                variables: Object.fromEntries(rows.map((r) => [r.name, r.value])),
              }))
            }
          />
        </TabsContent>
        <TabsContent value="settings" className="min-h-0 flex-1 overflow-auto">
          <SettingsEditor
            settings={draft.settings}
            onChange={(settings) => change((d) => ({ ...d, settings }))}
          />
        </TabsContent>
      </Tabs>
      {tab.path ? (
        <MoveSecretDialog
          open={moving !== null}
          onOpenChange={(open) => !open && setMoving(null)}
          path={tab.path}
          literal={moving}
          host={hostOf(bar)}
          onMoved={async () => {
            if (!tab.path) return;
            const read = await readRequest(tab.path, environment);
            useRequests.getState().markSaved(tab.key, tab.path, read.definition, read.written_out);
          }}
        />
      ) : null}
      <SaveAsDialog
        open={savingAs}
        onOpenChange={setSavingAs}
        collections={(collections.data?.collections ?? []).map((c) => c.name)}
        initialCollection={tab.collection}
        initialName={draft.name || ""}
        onSave={async (collection, name) => {
          const info = collections.data?.collections.find((c) => c.name === collection);
          const taken = new Set(
            [...(info?.requests ?? []), ...(info?.folders ?? [])].map(
              (item) => item.path.split("/").pop() ?? "",
            ),
          );
          const path = `${collection}/${freeName(slug(name), taken)}`;
          useRequests.getState().setTab(tab.key, { collection });
          update(tab.key, (d) => ({ ...d, name }));
          const current = useRequests.getState().tabs.find((t) => t.key === tab.key);
          if (current) await saveTab(current, path, refresh);
        }}
      />
    </section>
  );
}
