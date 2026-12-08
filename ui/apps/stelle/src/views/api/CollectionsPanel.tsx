import {
  Button,
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
  Cookie,
  Copy,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  type DropPlace,
  Ellipsis,
  FilePlus,
  Folder,
  FolderPlus,
  Globe,
  Input,
  Pencil,
  Plus,
  Search,
  Trash2,
  Tree,
  type TreeNode,
  toast,
  Upload,
} from "@stelle/ui";
import { type ReactNode, useCallback, useMemo, useState } from "react";
import { ApiError } from "../../api/client";
import { methodTone } from "../../requests/draft";
import { useCollections, useTreeAction } from "../../requests/queries";
import { useRequests } from "../../requests/store";
import type { CollectionInfo, FolderInfo, RequestInfo } from "../../requests/types";
import { ConfirmDialog, PromptDialog } from "./dialogs";

type Kind = "collection" | "folder" | "request";

type Item = {
  kind: Kind;
  /** `<collection>` for a collection, otherwise `<collection>/<path>`. */
  path: string;
  name: string;
  /** The parent's path; null for a collection. */
  parent: string | null;
};

/** A file name for a display name, the way the server makes one. */
export function slug(name: string): string {
  return (
    name
      .trim()
      .toLowerCase()
      .replace(/[^\p{L}\p{N}_.-]+/gu, "-")
      .replace(/^[-.]+|[-.]+$/g, "")
      .slice(0, 100) || "request"
  );
}

export function freeName(base: string, taken: ReadonlySet<string>): string {
  if (!taken.has(base)) return base;
  let n = 2;
  while (taken.has(`${base}-${n}`)) n += 1;
  return `${base}-${n}`;
}

const nodeId = (item: Item) => `${item.kind}:${item.path}`;

function methodLabel(method: string): ReactNode {
  return (
    <span className={`font-mono text-[10px] font-medium ${methodTone(method)} w-9 shrink-0`}>
      {method.length > 6 ? `${method.slice(0, 5)}…` : method}
    </span>
  );
}

function matches(request: RequestInfo, needle: string): boolean {
  return `${request.name} ${request.method} ${request.url}`.toLowerCase().includes(needle);
}

type Built = { nodes: TreeNode[]; items: Map<string, Item>; children: Map<string, Item[]> };

function build(collections: CollectionInfo[], needle: string): Built {
  const items = new Map<string, Item>();
  const children = new Map<string, Item[]>();

  const requestNode = (r: RequestInfo, parent: string): TreeNode | null => {
    if (needle && !matches(r, needle)) return null;
    const item: Item = { kind: "request", path: r.path, name: r.name, parent };
    items.set(nodeId(item), item);
    return {
      id: nodeId(item),
      text: `${r.method} ${r.name}`,
      label: (
        <span className="flex min-w-0 items-center gap-1.5">
          {methodLabel(r.method)}
          <span className="truncate">{r.name}</span>
        </span>
      ),
      tone: r.error ? "danger" : "normal",
    };
  };

  const folderNode = (f: FolderInfo, parent: string): TreeNode | null => {
    const item: Item = { kind: "folder", path: f.path, name: f.name, parent };
    items.set(nodeId(item), item);
    const kids = [
      ...f.folders.map((c) => folderNode(c, f.path)),
      ...f.requests.map((r) => requestNode(r, f.path)),
    ].filter((n): n is TreeNode => n !== null);
    children.set(f.path, [
      ...f.folders.map((c) => ({
        kind: "folder" as const,
        path: c.path,
        name: c.name,
        parent: f.path,
      })),
      ...f.requests.map((r) => ({
        kind: "request" as const,
        path: r.path,
        name: r.name,
        parent: f.path,
      })),
    ]);
    if (needle && kids.length === 0) return null;
    return {
      id: nodeId(item),
      text: f.name,
      label: f.name,
      icon: <Folder />,
      children: kids,
      hasChildren: kids.length > 0 || f.folders.length + f.requests.length > 0,
      tone: f.error ? "danger" : "normal",
    };
  };

  const nodes = collections
    .map((c): TreeNode | null => {
      const item: Item = { kind: "collection", path: c.name, name: c.title, parent: null };
      items.set(nodeId(item), item);
      const kids = [
        ...c.folders.map((f) => folderNode(f, c.name)),
        ...c.requests.map((r) => requestNode(r, c.name)),
      ].filter((n): n is TreeNode => n !== null);
      children.set(c.name, [
        ...c.folders.map((f) => ({
          kind: "folder" as const,
          path: f.path,
          name: f.name,
          parent: c.name,
        })),
        ...c.requests.map((r) => ({
          kind: "request" as const,
          path: r.path,
          name: r.name,
          parent: c.name,
        })),
      ]);
      if (needle && kids.length === 0) return null;
      return {
        id: nodeId(item),
        text: c.title,
        label: <span className="font-medium">{c.title}</span>,
        icon: <Globe />,
        meta: c.environments.length ? `${c.environments.length} env` : undefined,
        children: kids,
        hasChildren: true,
        tone: c.error ? "danger" : "normal",
      };
    })
    .filter((n): n is TreeNode => n !== null);
  return { nodes, items, children };
}

/** Where a drop puts the dragged item: the folder it goes into, and where among its kind. */
export function dropTarget(
  dragged: Item,
  target: Item,
  place: DropPlace,
  children: Map<string, Item[]>,
): { to: string; position: number | null } {
  if (place === "inside" || target.kind === "collection")
    return { to: target.path, position: null };
  const parent = target.parent ?? target.path;
  const siblings = (children.get(parent) ?? []).filter(
    (s) => s.kind === dragged.kind && s.path !== dragged.path,
  );
  if (target.kind !== dragged.kind) {
    // Folders come before requests, so a request dropped by a folder goes first among the
    // requests, and a folder dropped by a request goes last among the folders.
    return { to: parent, position: dragged.kind === "request" ? 0 : siblings.length };
  }
  const at = siblings.findIndex((s) => s.path === target.path);
  return { to: parent, position: at === -1 ? null : at + (place === "after" ? 1 : 0) };
}

type Dialog =
  | { type: "new-request" | "new-folder"; parent: string }
  | { type: "new-collection" }
  | { type: "rename"; item: Item }
  | { type: "delete"; item: Item }
  | null;

export function CollectionsPanel({
  onOpen,
  onImport,
  onEnvironments,
  onCookies,
}: {
  onOpen: (path: string) => void;
  onImport: (into: string | null) => void;
  onEnvironments: (collection: string) => void;
  onCookies: (collection: string) => void;
}) {
  const collections = useCollections();
  const run = useTreeAction();
  const activePath = useRequests((s) => s.tabs.find((t) => t.key === s.active)?.path ?? null);
  const renamePath = useRequests((s) => s.renamePath);
  const forgetPath = useRequests((s) => s.forgetPath);
  const [search, setSearch] = useState("");
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  const [menuFor, setMenuFor] = useState<Item | null>(null);
  const [dialog, setDialog] = useState<Dialog>(null);

  const needle = search.trim().toLowerCase();
  const built = useMemo(
    () => build(collections.data?.collections ?? [], needle),
    [collections.data, needle],
  );

  // While searching, every matching branch is open.
  const shownExpanded = useMemo(
    () => (needle ? new Set(built.items.keys()) : expanded),
    [needle, built, expanded],
  );

  const fail = useCallback((e: unknown) => {
    toast.error(e instanceof ApiError || e instanceof Error ? e.message : String(e));
  }, []);

  const takenIn = (parent: string) =>
    new Set((built.children.get(parent) ?? []).map((c) => c.path.split("/").pop() ?? ""));

  const newRequest = async (parent: string, name: string) => {
    const path = `${parent}/${freeName(slug(name), takenIn(parent))}`;
    await run("api_save_request", { request: path, definition: { name, method: "GET", url: "" } });
    setExpanded(
      (prev) => new Set([...prev, `collection:${parent.split("/")[0]}`, `folder:${parent}`]),
    );
    onOpen(path);
  };

  const move = async (draggedNode: TreeNode, targetNode: TreeNode, place: DropPlace) => {
    const dragged = built.items.get(draggedNode.id);
    const target = built.items.get(targetNode.id);
    if (!dragged || !target || dragged.kind === "collection") return;
    const { to, position } = dropTarget(dragged, target, place, built.children);
    try {
      const out = await run("api_move_item", {
        kind: dragged.kind,
        path: dragged.path,
        to,
        position,
      });
      if (out.path !== dragged.path) renamePath(dragged.path, out.path, dragged.kind === "folder");
    } catch (e) {
      fail(e);
    }
  };

  const menu = (
    item: Item,
    Entry: typeof ContextMenuItem | typeof DropdownMenuItem,
    Sep: typeof ContextMenuSeparator | typeof DropdownMenuSeparator,
  ) => {
    const holder = item.kind !== "request";
    const collection = item.path.split("/")[0] ?? item.path;
    return (
      <>
        {item.kind === "request" ? (
          <>
            <Entry onSelect={() => onOpen(item.path)}>Open</Entry>
            <Entry
              onSelect={async () => {
                try {
                  const out = await run("api_duplicate_request", { path: item.path });
                  onOpen(out.path);
                } catch (e) {
                  fail(e);
                }
              }}
            >
              <Copy aria-hidden />
              Duplicate
            </Entry>
          </>
        ) : null}
        {holder ? (
          <>
            <Entry onSelect={() => setDialog({ type: "new-request", parent: item.path })}>
              <FilePlus aria-hidden />
              New request
            </Entry>
            <Entry onSelect={() => setDialog({ type: "new-folder", parent: item.path })}>
              <FolderPlus aria-hidden />
              New folder
            </Entry>
          </>
        ) : null}
        {item.kind !== "collection" ? (
          <Entry onSelect={() => setDialog({ type: "rename", item })}>
            <Pencil aria-hidden />
            Rename
          </Entry>
        ) : null}
        {item.kind === "collection" ? (
          <>
            <Sep />
            <Entry onSelect={() => onEnvironments(collection)}>
              <Globe aria-hidden />
              Environments
            </Entry>
            <Entry onSelect={() => onCookies(collection)}>
              <Cookie aria-hidden />
              Cookies
            </Entry>
            <Entry onSelect={() => onImport(collection)}>
              <Upload aria-hidden />
              Import into this collection
            </Entry>
          </>
        ) : null}
        {item.kind !== "collection" ? (
          <>
            <Sep />
            <Entry onSelect={() => setDialog({ type: "delete", item })} className="text-danger">
              <Trash2 aria-hidden />
              Delete
            </Entry>
          </>
        ) : null}
      </>
    );
  };

  const empty = collections.data && collections.data.collections.length === 0;
  const firstCollection = collections.data?.collections[0]?.name ?? null;

  return (
    <div className="flex h-full min-h-0 flex-col bg-raised">
      <div className="flex h-8 shrink-0 items-center gap-1 border-line border-b px-2">
        <span className="text-muted text-xs">
          {collections.data?.collections.length ?? 0} collections
        </span>
        <div className="ml-auto flex items-center">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" aria-label="New">
                <Plus aria-hidden />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem
                disabled={firstCollection === null}
                onSelect={() =>
                  firstCollection && setDialog({ type: "new-request", parent: firstCollection })
                }
              >
                <FilePlus aria-hidden />
                New request
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => setDialog({ type: "new-collection" })}>
                <Globe aria-hidden />
                New collection
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => onImport(null)}>
                <Upload aria-hidden />
                Import
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
      <div className="relative shrink-0 border-line border-b p-1.5">
        <Search
          aria-hidden
          className="pointer-events-none absolute top-3 left-3 size-3.5 text-faint"
        />
        <Input
          aria-label="Search requests"
          placeholder="Search by name, method or URL"
          className="pl-7"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {collections.error ? (
          <p className="p-3 text-danger text-sm" role="alert">
            {collections.error.message}
          </p>
        ) : empty ? (
          <div className="flex flex-col items-start gap-2 p-3 text-muted text-sm">
            <p>
              No collections yet. Make one, or import what you have from Postman, Bruno, Insomnia,
              OpenAPI or curl.
            </p>
            <div className="flex gap-2">
              <Button size="sm" onClick={() => setDialog({ type: "new-collection" })}>
                New collection
              </Button>
              <Button size="sm" onClick={() => onImport(null)}>
                Import
              </Button>
            </div>
          </div>
        ) : needle && built.nodes.length === 0 ? (
          <p className="p-3 text-muted text-sm">No request matches "{search.trim()}".</p>
        ) : (
          <ContextMenu>
            <ContextMenuTrigger asChild>
              <div>
                <Tree
                  label="Collections, folders and requests"
                  nodes={built.nodes}
                  expanded={shownExpanded}
                  onExpandedChange={(id, open) =>
                    setExpanded((prev) => {
                      const next = new Set(prev);
                      if (open) next.add(id);
                      else next.delete(id);
                      return next;
                    })
                  }
                  activateOnClick
                  selected={activePath ? `request:${activePath}` : null}
                  onActivate={(node) => {
                    const item = built.items.get(node.id);
                    if (item?.kind === "request") onOpen(item.path);
                  }}
                  onContextMenu={(node) => setMenuFor(built.items.get(node.id) ?? null)}
                  canDrag={(node) => built.items.get(node.id)?.kind !== "collection"}
                  canHold={(node) => built.items.get(node.id)?.kind !== "request"}
                  onMove={move}
                  renderActions={(node) => {
                    const item = built.items.get(node.id);
                    if (!item) return null;
                    return (
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button
                            variant="ghost"
                            size="icon-sm"
                            aria-label={`Actions for ${item.name}`}
                            onClick={(e) => e.stopPropagation()}
                          >
                            <Ellipsis aria-hidden />
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end">
                          {menu(item, DropdownMenuItem, DropdownMenuSeparator)}
                        </DropdownMenuContent>
                      </DropdownMenu>
                    );
                  }}
                />
              </div>
            </ContextMenuTrigger>
            {menuFor ? (
              <ContextMenuContent>
                {menu(menuFor, ContextMenuItem, ContextMenuSeparator)}
              </ContextMenuContent>
            ) : null}
          </ContextMenu>
        )}
      </div>

      <PromptDialog
        open={dialog?.type === "new-request"}
        onOpenChange={(open) => !open && setDialog(null)}
        title="New request"
        label="Name"
        initial="New request"
        submitLabel="Create"
        onSubmit={(name) =>
          dialog?.type === "new-request" ? newRequest(dialog.parent, name) : Promise.resolve()
        }
      />
      <PromptDialog
        open={dialog?.type === "new-folder"}
        onOpenChange={(open) => !open && setDialog(null)}
        title="New folder"
        label="Name"
        submitLabel="Create"
        onSubmit={async (name) => {
          if (dialog?.type !== "new-folder") return;
          await run("api_create_folder", { parent: dialog.parent, name: slug(name), title: name });
        }}
      />
      <PromptDialog
        open={dialog?.type === "new-collection"}
        onOpenChange={(open) => !open && setDialog(null)}
        title="New collection"
        description="A folder under collections/ in the workspace, with a collection.yaml."
        label="Name"
        submitLabel="Create"
        onSubmit={async (name) => {
          await run("api_create_collection", { name: slug(name), title: name });
        }}
      />
      <PromptDialog
        open={dialog?.type === "rename"}
        onOpenChange={(open) => !open && setDialog(null)}
        title={dialog?.type === "rename" ? `Rename ${dialog.item.kind}` : "Rename"}
        description="The file is renamed to match when that name is free."
        label="Name"
        initial={dialog?.type === "rename" ? dialog.item.name : ""}
        submitLabel="Rename"
        onSubmit={async (name) => {
          if (dialog?.type !== "rename") return;
          const { item } = dialog;
          const out = await run("api_rename_item", { kind: item.kind, path: item.path, name });
          if (out.path !== item.path) renamePath(item.path, out.path, item.kind === "folder");
        }}
      />
      <ConfirmDialog
        open={dialog?.type === "delete"}
        onOpenChange={(open) => !open && setDialog(null)}
        title={dialog?.type === "delete" ? `Delete ${dialog.item.name}?` : "Delete?"}
        description={
          dialog?.type === "delete"
            ? dialog.item.kind === "folder"
              ? `The folder ${dialog.item.path} and every request in it go. Send history stays.`
              : `The file for ${dialog.item.path} goes. Send history stays.`
            : ""
        }
        confirmLabel="Delete"
        onConfirm={async () => {
          if (dialog?.type !== "delete") return;
          const { item } = dialog;
          await run("api_delete_item", { kind: item.kind, path: item.path });
          forgetPath(item.path, item.kind === "folder");
        }}
      />
    </div>
  );
}
