import {
  ArrowLeftRight,
  Button,
  Checkbox,
  cn,
  Dialog,
  DialogBody,
  DialogContent,
  DialogHeader,
  DialogTitle,
  formatBytes,
  formatDuration,
  Input,
  toast,
} from "@stelle/ui";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, callAction } from "../../api/client";
import { emptyRequest, methodTone } from "../../requests/draft";
import { useHistory } from "../../requests/queries";
import type { HistoryItem, RequestDef, SendOut } from "../../requests/types";
import { parseQuery } from "../../requests/url";

const REDACTED = "[redacted]";

/** A new request from what a send put on the wire. Redacted headers stay out. */
export function draftFromSent(sent: NonNullable<SendOut["request"]>): RequestDef {
  const base = emptyRequest();
  const [url = "", search = ""] = sent.url.split("?", 2) as [string, string?];
  const headers = sent.headers
    .filter((h) => h.value !== REDACTED && h.name.toLowerCase() !== "content-length")
    .map((h) => ({ name: h.name, value: h.value }));
  const type = headers.find((h) => h.name.toLowerCase() === "content-type")?.value ?? "";
  let body: RequestDef["body"] = { type: "none" };
  if (sent.body) {
    body = type.includes("json")
      ? { type: "json", content: sent.body }
      : { type: "text", content: sent.body, content_type: type || "text/plain" };
  }
  return {
    ...base,
    method: sent.method,
    url,
    query: search ? parseQuery(search) : [],
    headers: headers.filter(
      (h) => !(body.type === "json" && h.name.toLowerCase() === "content-type"),
    ),
    body,
  };
}

function statusTone(item: HistoryItem): string {
  if (item.status === null) return "text-danger";
  if (item.status >= 500) return "text-danger";
  if (item.status >= 400) return "text-warning";
  return "text-success";
}

function shown(out: SendOut | undefined): string {
  const text = out?.response?.body_text;
  if (text == null) return out?.response?.body_note ?? out?.error?.message ?? "";
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}

function Side({ out, other }: { out: SendOut | undefined; other: string[] }) {
  const lines = shown(out).split("\n");
  return (
    <div className="flex min-w-0 flex-col">
      <p className="shrink-0 border-line border-b px-2 py-1 font-mono text-xs">
        {out?.request ? `${out.request.method} ${out.request.url}` : "Loading"}
        <br />
        <span className="text-muted">
          {out?.response ? `${out.response.status} ${out.response.reason}` : out?.status}
          {out?.timing ? ` · ${formatDuration(out.timing.total_ms / 1000)}` : ""}
          {out?.response ? ` · ${formatBytes(out.response.size_bytes)}` : ""}
        </span>
      </p>
      <pre className="min-h-0 flex-1 overflow-auto p-2 font-mono text-xs leading-5">
        {lines.map((line, i) => (
          <div
            // biome-ignore lint/suspicious/noArrayIndexKey: lines are compared by position
            key={i}
            className={cn(other[i] !== line && "bg-warning-soft")}
          >
            {line || " "}
          </div>
        ))}
      </pre>
    </div>
  );
}

function CompareDialog({ ids, onClose }: { ids: [string, string] | null; onClose: () => void }) {
  const get = (id: string | undefined) => ({
    queryKey: ["api", "send", id],
    queryFn: () => callAction<SendOut>("api_get_response", { send_id: id, raw: true }),
    enabled: id !== undefined,
  });
  const a = useQuery(get(ids?.[0]));
  const b = useQuery(get(ids?.[1]));
  const left = shown(a.data).split("\n");
  const right = shown(b.data).split("\n");
  return (
    <Dialog open={ids !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="h-[80vh] w-[min(80rem,calc(100vw-2rem))]">
        <DialogHeader>
          <DialogTitle>Compare two responses</DialogTitle>
        </DialogHeader>
        <DialogBody className="grid min-h-0 flex-1 grid-cols-2 gap-2 p-0">
          <Side out={a.data} other={right} />
          <Side out={b.data} other={left} />
        </DialogBody>
      </DialogContent>
    </Dialog>
  );
}

/** Past sends, newest first. Open one as a new request, or compare two. */
export function HistoryPanel({
  onOpenSaved,
  onOpenNew,
}: {
  onOpenSaved: (path: string, result: SendOut) => void;
  onOpenNew: (draft: RequestDef, collection: string | null, result: SendOut) => void;
}) {
  const [filter, setFilter] = useState("");
  const [method, setMethod] = useState("");
  const [status, setStatus] = useState("");
  const [since, setSince] = useState("");
  const code = Number(status);
  const history = useHistory({
    url: filter.trim() || undefined,
    method: method.trim().toUpperCase() || undefined,
    status: Number.isInteger(code) && code >= 100 && code <= 599 ? code : undefined,
    since: since ? new Date(`${since}T00:00:00`).toISOString() : undefined,
  });
  const [picked, setPicked] = useState<string[]>([]);
  const [comparing, setComparing] = useState<[string, string] | null>(null);
  const sends = history.data?.sends ?? [];

  const open = async (item: HistoryItem, asNew: boolean) => {
    try {
      const out = await callAction<SendOut>("api_get_response", { send_id: item.id, raw: true });
      if (item.request_path && !asNew) onOpenSaved(item.request_path, out);
      else if (out.request) onOpenNew(draftFromSent(out.request), item.collection, out);
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : String(e));
    }
  };

  const toggle = (id: string) =>
    setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p.slice(-1), id]));

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 gap-1 p-2">
        <Input
          aria-label="Filter history by URL"
          placeholder="Filter by URL"
          className="h-7"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label="Compare the two ticked responses"
          title="Compare the two ticked responses"
          disabled={picked.length !== 2}
          onClick={() => setComparing([picked[0] ?? "", picked[1] ?? ""])}
        >
          <ArrowLeftRight aria-hidden />
        </Button>
      </div>
      <div className="flex shrink-0 gap-1 border-line border-b px-2 pb-2">
        <Input
          aria-label="Filter history by method"
          placeholder="Method"
          className="h-7 w-20 font-mono uppercase"
          value={method}
          onChange={(e) => setMethod(e.target.value)}
        />
        <Input
          aria-label="Filter history by status"
          placeholder="Status"
          inputMode="numeric"
          className="h-7 w-16"
          value={status}
          onChange={(e) => setStatus(e.target.value)}
        />
        <Input
          aria-label="Sends since"
          type="date"
          className="h-7 min-w-0 flex-1"
          value={since}
          onChange={(e) => setSince(e.target.value)}
        />
      </div>
      <ul className="min-h-0 flex-1 overflow-auto" aria-label="History">
        {history.isPending ? <li className="p-3 text-muted text-sm">Loading</li> : null}
        {!history.isPending && sends.length === 0 ? (
          <li className="p-3 text-muted text-sm">No sends yet.</li>
        ) : null}
        {sends.map((item) => (
          <li
            key={item.id}
            className="group flex items-start gap-1.5 border-line border-b px-2 py-1"
          >
            <Checkbox
              className="mt-1"
              aria-label="Tick to compare"
              checked={picked.includes(item.id)}
              onCheckedChange={() => toggle(item.id)}
            />
            <button
              type="button"
              className="min-w-0 flex-1 text-left"
              onClick={() => void open(item, false)}
              title={item.request_path ? `Open ${item.request_path}` : "Open as a new request"}
            >
              <span className="flex items-center gap-1.5 text-xs">
                <span className={cn("font-mono font-semibold", methodTone(item.method))}>
                  {item.method}
                </span>
                <span className={cn("tabular", statusTone(item))}>
                  {item.status ?? item.outcome}
                </span>
                <span className="ml-auto text-faint">
                  {new Date(item.started_at).toLocaleTimeString()}
                </span>
              </span>
              <span className="block truncate font-mono text-xs">{item.url}</span>
              {item.actor !== "user" ? (
                <span className="text-faint text-xs">by {item.actor}</span>
              ) : null}
            </button>
            {item.request_path ? (
              <Button
                size="sm"
                variant="ghost"
                className="opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
                title="Open what was sent as a new, unsaved request"
                onClick={() => void open(item, true)}
              >
                As new
              </Button>
            ) : null}
          </li>
        ))}
      </ul>
      <CompareDialog ids={comparing} onClose={() => setComparing(null)} />
    </div>
  );
}
