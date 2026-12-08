import {
  Button,
  Cookie,
  cn,
  Globe,
  PanelBottom,
  PanelRight,
  Plus,
  ResizableGroup,
  ResizableHandle,
  ResizablePanel,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  toast,
  X,
} from "@stelle/ui";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError } from "../../api/client";
import { methodTone } from "../../requests/draft";
import { readRequest, useCollections } from "../../requests/queries";
import { isDirty, type RequestTab, useRequests } from "../../requests/store";
import type { RequestDef, SendOut } from "../../requests/types";
import { type AppCommand, useCommands } from "../../shell/commands";
import { CollectionsPanel } from "./CollectionsPanel";
import { CookiesDialog } from "./CookiesDialog";
import { CopyAsMenu } from "./CopyAsMenu";
import { ConfirmDialog } from "./dialogs";
import { EnvironmentDialog } from "./EnvironmentDialog";
import { HistoryPanel } from "./HistoryPanel";
import { ImportDialog } from "./ImportDialog";
import { RequestEditor } from "./RequestEditor";
import { ResponsePane } from "./ResponsePane";
import { useSend } from "./useSend";

const NO_ENV = "__none__";

function tabLabel(tab: RequestTab): string {
  return tab.draft.name || tab.path?.split("/").pop() || "New request";
}

function TabBar({ onAsk }: { onAsk: (tab: RequestTab) => void }) {
  const tabs = useRequests((s) => s.tabs);
  const active = useRequests((s) => s.active);
  const setActive = useRequests((s) => s.setActive);
  const openNew = useRequests((s) => s.openNew);
  const activeCollection = tabs.find((t) => t.key === active)?.collection ?? null;
  return (
    <div className="flex h-9 shrink-0 items-stretch border-line border-b bg-raised">
      <div role="tablist" aria-label="Open requests" className="flex min-w-0 overflow-x-auto">
        {tabs.map((tab) => {
          const dirty = isDirty(tab);
          return (
            <div
              key={tab.key}
              className={cn(
                "group flex max-w-56 shrink-0 items-center gap-1 border-line border-r pr-1 pl-2 text-sm",
                tab.key === active ? "bg-canvas" : "text-muted hover:bg-sunken",
              )}
            >
              <button
                type="button"
                role="tab"
                aria-selected={tab.key === active}
                className="flex min-w-0 items-center gap-1.5"
                title={tab.path ?? "Not saved yet"}
                onClick={() => setActive(tab.key)}
                onAuxClick={(e) => e.button === 1 && onAsk(tab)}
              >
                <span
                  className={cn("font-mono font-semibold text-xs", methodTone(tab.draft.method))}
                >
                  {tab.draft.method}
                </span>
                <span className={cn("truncate", !tab.path && "italic")}>{tabLabel(tab)}</span>
                {dirty ? (
                  <span
                    className="size-1.5 shrink-0 rounded-full bg-accent"
                    title="Unsaved changes"
                  />
                ) : null}
              </button>
              <Button
                variant="ghost"
                size="icon-sm"
                className="size-5 opacity-60 group-hover:opacity-100"
                aria-label={`Close ${tabLabel(tab)}`}
                onClick={() => onAsk(tab)}
              >
                <X aria-hidden />
              </Button>
            </div>
          );
        })}
      </div>
      <Button
        variant="ghost"
        size="icon-sm"
        className="m-1 shrink-0"
        aria-label="New request"
        title="New request"
        onClick={() => openNew(activeCollection)}
      >
        <Plus aria-hidden />
      </Button>
    </div>
  );
}

/** The API client: collections and history on the left, open requests and responses on the right. */
export function ApiScreen() {
  const tabs = useRequests((s) => s.tabs);
  const activeKey = useRequests((s) => s.active);
  const layout = useRequests((s) => s.layout);
  const setLayout = useRequests((s) => s.setLayout);
  const environments = useRequests((s) => s.environments);
  const setEnvironment = useRequests((s) => s.setEnvironment);
  const collections = useCollections();
  const { send, cancel } = useSend();
  const [side, setSide] = useState<"collections" | "history">("collections");
  const [importing, setImporting] = useState<{ into: string | null } | null>(null);
  const [envFor, setEnvFor] = useState<string | null>(null);
  const [cookiesFor, setCookiesFor] = useState<string | null>(null);
  const [closing, setClosing] = useState<RequestTab | null>(null);

  const tab = tabs.find((t) => t.key === activeKey) ?? null;
  const collection = tab?.collection ?? null;
  const environment = collection ? (environments[collection] ?? null) : null;
  const envNames = useMemo(
    () => collections.data?.collections.find((c) => c.name === collection)?.environments ?? [],
    [collections.data, collection],
  );

  const openSaved = useCallback(async (path: string, result?: SendOut) => {
    const state = useRequests.getState();
    const existing = state.tabs.find((t) => t.path === path);
    if (existing) {
      state.setActive(existing.key);
      if (result) state.setTab(existing.key, { result });
      return;
    }
    try {
      const env = state.environments[path.split("/")[0] ?? ""] ?? null;
      const read = await readRequest(path, env);
      const key = useRequests.getState().openSaved(path, read.definition, read.written_out);
      useRequests.getState().setTab(key, { problem: read.problem, result: result ?? null });
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : String(e));
    }
  }, []);

  // What would stop a send, such as an undefined variable, depends on the environment.
  // Check again when it changes, for a saved request without unsaved changes.
  const tabKey = tab?.key ?? null;
  const tabPath = tab?.path ?? null;
  const tabClean = tab ? !isDirty(tab) : false;
  useEffect(() => {
    if (!tabKey || !tabPath || !tabClean) return;
    let live = true;
    readRequest(tabPath, environment)
      .then((read) => live && useRequests.getState().setTab(tabKey, { problem: read.problem }))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [tabKey, tabPath, tabClean, environment]);

  // Reopen the requests that were open last time.
  useEffect(() => {
    const { restore, doneRestoring } = useRequests.getState();
    if (!restore.paths.length) return;
    doneRestoring();
    void (async () => {
      for (const path of restore.paths) await openSaved(path).catch(() => undefined);
      const again = useRequests.getState();
      const wanted = again.tabs.find((t) => t.path === restore.active);
      if (wanted) again.setActive(wanted.key);
    })();
  }, [openSaved]);

  const close = (target: RequestTab) => {
    if (isDirty(target) && (target.path !== null || target.draft.url)) setClosing(target);
    else useRequests.getState().close(target.key);
  };

  const commands = useMemo<AppCommand[]>(
    () => [
      {
        id: "api.new",
        label: "API: new request",
        group: "API",
        run: () => useRequests.getState().openNew(collection),
      },
      {
        id: "api.send",
        label: "API: send the request",
        group: "API",
        shortcut: { mod: true, code: "Enter" },
        disabled: !tab || tab.sendingId !== null,
        run: () => tab && void send(tab, environment),
      },
      {
        id: "api.save",
        label: "API: save the request",
        group: "API",
        shortcut: { mod: true, code: "KeyS" },
        disabled: !tab,
        run: () => document.dispatchEvent(new CustomEvent("stelle:api-save")),
      },
      {
        id: "api.import",
        label: "API: import requests",
        group: "API",
        run: () => setImporting({ into: collection }),
      },
      {
        id: "api.layout",
        label:
          layout === "below"
            ? "API: response beside the request"
            : "API: response below the request",
        group: "API",
        run: () => setLayout(layout === "below" ? "beside" : "below"),
      },
    ],
    [tab, collection, environment, layout, send, setLayout],
  );
  useCommands(commands);

  const vertical = layout === "below";

  return (
    <ResizableGroup orientation="horizontal" id="api-main">
      <ResizablePanel id="api-side" defaultSize="20%" minSize={200} maxSize="40%">
        <div className="flex h-full min-h-0 flex-col bg-raised">
          <div
            className="flex shrink-0 gap-1 border-line border-b p-1"
            role="tablist"
            aria-label="Side panel"
          >
            {(["collections", "history"] as const).map((s) => (
              <button
                key={s}
                type="button"
                role="tab"
                aria-selected={side === s}
                className={cn(
                  "h-7 flex-1 rounded-xs text-sm",
                  side === s ? "bg-canvas font-medium shadow-xs" : "text-muted hover:bg-sunken",
                )}
                onClick={() => setSide(s)}
              >
                {s === "collections" ? "Collections" : "History"}
              </button>
            ))}
          </div>
          <div className="min-h-0 flex-1">
            {side === "collections" ? (
              <CollectionsPanel
                onOpen={(path) => void openSaved(path)}
                onImport={(into) => setImporting({ into })}
                onEnvironments={setEnvFor}
                onCookies={setCookiesFor}
              />
            ) : (
              <HistoryPanel
                onOpenSaved={(path, result) => void openSaved(path, result)}
                onOpenNew={(draft: RequestDef, coll, result) => {
                  const key = useRequests.getState().openNew(coll, draft);
                  useRequests.getState().setTab(key, { result });
                }}
              />
            )}
          </div>
        </div>
      </ResizablePanel>
      <ResizableHandle />
      <ResizablePanel id="api-work" minSize="50%">
        <div className="flex h-full min-h-0 flex-col">
          <TabBar onAsk={close} />
          {tab ? (
            <>
              <div className="flex h-9 shrink-0 items-center gap-2 border-line border-b px-2 text-sm">
                <span className="truncate font-mono text-muted text-xs">
                  {tab.path ??
                    (collection ? `${collection}/ (not saved)` : "Not saved, no collection")}
                </span>
                <div className="ml-auto flex items-center gap-1">
                  {collection ? (
                    <>
                      <Select
                        value={environment ?? NO_ENV}
                        onValueChange={(v) => setEnvironment(collection, v === NO_ENV ? null : v)}
                      >
                        <SelectTrigger aria-label="Environment" className="h-7 w-44">
                          <Globe className="size-3.5 text-muted" aria-hidden />
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value={NO_ENV}>No environment</SelectItem>
                          {envNames.map((e) => (
                            <SelectItem key={e} value={e}>
                              {e}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      <Button size="sm" variant="ghost" onClick={() => setEnvFor(collection)}>
                        Edit
                      </Button>
                      <Button
                        size="icon-sm"
                        variant="ghost"
                        aria-label="Cookies"
                        title="Cookies"
                        onClick={() => setCookiesFor(collection)}
                      >
                        <Cookie aria-hidden />
                      </Button>
                    </>
                  ) : null}
                  <CopyAsMenu path={tab.path} environment={environment} disabled={isDirty(tab)} />
                  <Button
                    size="icon-sm"
                    variant="ghost"
                    aria-label={
                      vertical
                        ? "Show the response beside the request"
                        : "Show the response below the request"
                    }
                    title={vertical ? "Response beside" : "Response below"}
                    onClick={() => setLayout(vertical ? "beside" : "below")}
                  >
                    {vertical ? <PanelRight aria-hidden /> : <PanelBottom aria-hidden />}
                  </Button>
                </div>
              </div>
              <div className="min-h-0 flex-1">
                <ResizableGroup
                  key={layout}
                  orientation={vertical ? "vertical" : "horizontal"}
                  id={`api-split-${layout}`}
                >
                  <ResizablePanel id="api-request" defaultSize="50%" minSize="20%">
                    <RequestEditor
                      key={tab.key}
                      tab={tab}
                      environment={environment}
                      onSend={() => void send(tab, environment)}
                      onCancel={() => void cancel(tab)}
                    />
                  </ResizablePanel>
                  <ResizableHandle />
                  <ResizablePanel id="api-response" defaultSize="50%" minSize="15%">
                    <ResponsePane result={tab.result} sending={tab.sendingId !== null} />
                  </ResizablePanel>
                </ResizableGroup>
              </div>
            </>
          ) : (
            <div className="flex flex-col items-start gap-3 p-4 text-sm">
              <p className="max-w-[60ch] text-muted">
                Open a request from a collection on the left, or start one here. Requests are YAML
                files in the workspace, so they diff and review like code.
              </p>
              <div className="flex gap-2">
                <Button variant="primary" onClick={() => useRequests.getState().openNew(null)}>
                  New request
                </Button>
                <Button onClick={() => setImporting({ into: null })}>Import</Button>
              </div>
            </div>
          )}
        </div>
      </ResizablePanel>
      <ImportDialog
        open={importing !== null}
        onOpenChange={(open) => !open && setImporting(null)}
        into={importing?.into ?? null}
      />
      {envFor ? (
        <EnvironmentDialog
          open
          onOpenChange={(open) => !open && setEnvFor(null)}
          collection={envFor}
          initial={environments[envFor] ?? null}
        />
      ) : null}
      {cookiesFor ? (
        <CookiesDialog
          open
          onOpenChange={(open) => !open && setCookiesFor(null)}
          collection={cookiesFor}
          environment={environments[cookiesFor] ?? null}
        />
      ) : null}
      <ConfirmDialog
        open={closing !== null}
        onOpenChange={(open) => !open && setClosing(null)}
        title={`Close ${closing ? tabLabel(closing) : ""} without saving?`}
        description="Its unsaved changes are lost. The file stays as it was."
        confirmLabel="Close"
        onConfirm={async () => {
          if (closing) useRequests.getState().close(closing.key);
        }}
      />
    </ResizableGroup>
  );
}
