import {
  Button,
  CircleX,
  Copy,
  cn,
  Download,
  formatBytes,
  formatDuration,
  Input,
  LoaderCircle,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  TriangleExclamationPoint,
  toast,
} from "@stelle/ui";
import { useMemo, useState } from "react";
import { JsonPathError, query } from "../../requests/jsonpath";
import type { Header, ResponseOut, SendOut, Timing } from "../../requests/types";
import { JsonTree } from "./JsonTree";

type BodyView = "pretty" | "raw" | "preview" | "hex";

function statusTone(status: number): string {
  if (status >= 500) return "bg-danger-soft text-danger";
  if (status >= 400) return "bg-warning-soft text-warning";
  if (status >= 300) return "bg-accent-soft text-accent";
  return "bg-success-soft text-success";
}

function decodeBase64(text: string): Uint8Array {
  const raw = atob(text);
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

/** Offset, sixteen bytes in hex and their printable characters, one line each. */
export function hexDump(bytes: Uint8Array, limit = 64 * 1024): string {
  const lines: string[] = [];
  const end = Math.min(bytes.length, limit);
  for (let at = 0; at < end; at += 16) {
    const row = bytes.subarray(at, Math.min(at + 16, end));
    const hex = Array.from(row, (b) => b.toString(16).padStart(2, "0")).join(" ");
    const text = Array.from(row, (b) => (b >= 32 && b < 127 ? String.fromCharCode(b) : ".")).join(
      "",
    );
    lines.push(`${at.toString(16).padStart(8, "0")}  ${hex.padEnd(47)}  ${text}`);
  }
  if (bytes.length > end) lines.push(`… ${formatBytes(bytes.length - end)} more`);
  return lines.join("\n");
}

function TimingBar({ timing }: { timing: Timing }) {
  const parts = [
    { label: "Connect", ms: timing.connect_ms, tone: "bg-line-strong" },
    { label: "TLS", ms: timing.tls_ms, tone: "bg-warning" },
    {
      label: "Waiting",
      ms:
        timing.ttfb_ms !== null
          ? Math.max(0, timing.ttfb_ms - (timing.connect_ms ?? 0) - (timing.tls_ms ?? 0))
          : null,
      tone: "bg-accent",
    },
    { label: "Download", ms: timing.download_ms, tone: "bg-success" },
  ].filter((p): p is { label: string; ms: number; tone: string } => p.ms !== null && p.ms > 0);
  const total = Math.max(timing.total_ms, 1);
  const title = parts.map((p) => `${p.label} ${formatDuration(p.ms / 1000)}`).join(", ");
  return (
    <div
      className="flex h-1.5 w-28 overflow-hidden rounded-full bg-sunken"
      role="img"
      aria-label={title || "Timing"}
      title={title}
    >
      {parts.map((p) => (
        <span key={p.label} className={p.tone} style={{ width: `${(p.ms / total) * 100}%` }} />
      ))}
    </div>
  );
}

function HeadersTable({ headers, label }: { headers: Header[]; label: string }) {
  if (!headers.length) return <p className="p-3 text-muted text-sm">No headers.</p>;
  return (
    <table className="w-full table-fixed border-collapse text-sm" aria-label={label}>
      <tbody>
        {headers.map((h, i) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: headers repeat, so the index is part of the key
          <tr key={`${h.name}-${i}`} className="border-line border-b align-top">
            <td className="w-[30%] px-2 py-1 font-mono text-muted">{h.name}</td>
            <td className="break-all px-2 py-1 font-mono">{h.value}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

type CookieRow = { name: string; attributes: string };

function cookiesFrom(headers: Header[]): CookieRow[] {
  return headers
    .filter((h) => h.name.toLowerCase() === "set-cookie")
    .map((h) => {
      const [pair = "", ...rest] = h.value.split(";");
      return { name: pair.split("=")[0]?.trim() ?? "", attributes: rest.join(";").trim() };
    });
}

function Body({ response, sendId }: { response: ResponseOut; sendId: string }) {
  const type = (response.content_type ?? "").toLowerCase();
  const isJson = type.includes("json");
  const isImage = type.startsWith("image/") && response.body_base64 !== null;
  const isHtml = type.includes("html");
  const binary = response.body_base64 !== null;
  const [view, setView] = useState<BodyView>(isImage ? "preview" : binary ? "hex" : "pretty");
  const [path, setPath] = useState("");

  const parsed = useMemo(() => {
    if (!isJson || response.body_text === null) return undefined;
    try {
      return { value: JSON.parse(response.body_text) as unknown };
    } catch {
      return undefined;
    }
  }, [isJson, response.body_text]);

  const filtered = useMemo(() => {
    if (!parsed || !path.trim()) return null;
    try {
      return { matches: query(parsed.value, path.trim()), error: null };
    } catch (e) {
      return { matches: [], error: e instanceof JsonPathError ? e.message : String(e) };
    }
  }, [parsed, path]);

  const bytes = useMemo(
    () => (response.body_base64 ? decodeBase64(response.body_base64) : null),
    [response.body_base64],
  );

  const views: { value: BodyView; label: string }[] = binary
    ? [
        ...(isImage ? [{ value: "preview" as const, label: "Image" }] : []),
        { value: "hex", label: "Hex" },
      ]
    : [
        { value: "pretty", label: parsed ? "Tree" : "Text" },
        { value: "raw", label: "Raw" },
        ...(isHtml ? [{ value: "preview" as const, label: "HTML source" }] : []),
      ];

  const copy = async () => {
    if (response.body_text === null) return;
    await navigator.clipboard.writeText(response.body_text);
    toast.success("Copied the body");
  };

  const pretty =
    parsed && view === "raw"
      ? response.body_text
      : parsed
        ? JSON.stringify(parsed.value, null, 2)
        : response.body_text;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-8 shrink-0 items-center gap-1 border-line border-b px-2">
        <div className="flex gap-0.5" role="radiogroup" aria-label="Show the body as">
          {views.map((v) => (
            // biome-ignore lint/a11y/useSemanticElements: a row of toggle buttons reads better than radio inputs here
            <button
              key={v.value}
              type="button"
              role="radio"
              aria-checked={view === v.value}
              className={cn(
                "h-6 rounded-xs px-2 text-xs",
                view === v.value ? "bg-accent-soft text-accent" : "text-muted hover:bg-sunken",
              )}
              onClick={() => setView(v.value)}
            >
              {v.label}
            </button>
          ))}
        </div>
        {parsed && view === "pretty" ? (
          <Input
            aria-label="JSONPath filter"
            placeholder="Filter with JSONPath, like $.items[*].id"
            className="ml-2 h-6 max-w-80 font-mono text-xs"
            value={path}
            onChange={(e) => setPath(e.target.value)}
          />
        ) : null}
        <div className="ml-auto flex gap-1">
          {response.body_text !== null ? (
            <Button size="sm" variant="ghost" onClick={() => void copy()}>
              <Copy aria-hidden />
              Copy
            </Button>
          ) : null}
          {sendId ? (
            <Button size="sm" variant="ghost" asChild>
              <a href={`/api/sends/${encodeURIComponent(sendId)}/body`} download>
                <Download aria-hidden />
                Download
              </a>
            </Button>
          ) : null}
        </div>
      </div>
      {response.body_note ? (
        <p className="shrink-0 border-line border-b px-2 py-1 text-muted text-xs">
          {response.body_note}
        </p>
      ) : null}
      <div className="min-h-0 flex-1 overflow-auto">
        {response.body_text === null && !binary ? (
          <p className="p-3 text-muted text-sm">The response has no body.</p>
        ) : view === "preview" && isImage && response.body_base64 ? (
          <div className="p-3">
            <img
              alt="The response body"
              className="max-h-[60vh] max-w-full border border-line"
              src={`data:${response.content_type};base64,${response.body_base64}`}
            />
          </div>
        ) : view === "hex" && bytes ? (
          <pre className="p-2 font-mono text-xs leading-5">{hexDump(bytes)}</pre>
        ) : view === "pretty" && parsed ? (
          filtered ? (
            filtered.error ? (
              <p className="p-3 text-danger text-sm" role="alert">
                {filtered.error}
              </p>
            ) : filtered.matches.length === 0 ? (
              <p className="p-3 text-muted text-sm">Nothing matches {path.trim()}.</p>
            ) : (
              <JsonTree
                value={filtered.matches.length === 1 ? filtered.matches[0] : filtered.matches}
              />
            )
          ) : (
            <JsonTree value={parsed.value} />
          )
        ) : (
          <pre className="whitespace-pre-wrap break-all p-2 font-mono text-sm">{pretty}</pre>
        )}
      </div>
    </div>
  );
}

/** The result of the last send: the status, how long it took and what came back. */
export function ResponsePane({ result, sending }: { result: SendOut | null; sending: boolean }) {
  const [tab, setTab] = useState("body");

  if (sending) {
    return (
      <div className="flex h-full items-center justify-center gap-2 text-muted text-sm">
        <LoaderCircle className="size-4 animate-spin" aria-hidden />
        Waiting for the response
      </div>
    );
  }
  if (!result) {
    return (
      <p className="p-3 text-muted text-sm">
        Send the request to see the response here. Ctrl+Enter sends, Ctrl+S saves.
      </p>
    );
  }
  const response = result.response;
  const cookies = response ? cookiesFrom(response.headers) : [];

  return (
    <section className="flex h-full min-h-0 flex-col" aria-label="Response">
      <div className="flex min-h-9 shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-line border-b px-2 py-1 text-sm">
        {response ? (
          <span
            className={cn("rounded-xs px-1.5 font-mono font-semibold", statusTone(response.status))}
          >
            {response.status} {response.reason}
          </span>
        ) : result.status === "cancelled" ? (
          <span className="text-muted">Cancelled</span>
        ) : (
          <span className="flex items-center gap-1 text-danger">
            <CircleX className="size-4" aria-hidden />
            Failed
          </span>
        )}
        {result.timing ? (
          <span className="flex items-center gap-2">
            <span className="tabular text-muted">
              {formatDuration(result.timing.total_ms / 1000)}
            </span>
            <TimingBar timing={result.timing} />
          </span>
        ) : null}
        {response ? (
          <span className="tabular text-muted">{formatBytes(response.size_bytes)}</span>
        ) : null}
        {response?.http_version ? (
          <span className="text-faint text-xs">{response.http_version}</span>
        ) : null}
        {result.redirects.length ? (
          <span
            className="text-faint text-xs"
            title={result.redirects.map((h) => `${h.status} ${h.url}`).join("\n")}
          >
            {result.redirects.length} redirect{result.redirects.length > 1 ? "s" : ""}
          </span>
        ) : null}
      </div>
      {result.error ? (
        <p
          className="shrink-0 border-line border-b bg-danger-soft px-2 py-1.5 text-danger text-sm"
          role="alert"
        >
          {result.error.message}
        </p>
      ) : null}
      {result.warnings.map((w) => (
        <p
          key={w}
          className="flex shrink-0 items-start gap-1.5 border-line border-b px-2 py-1 text-warning text-xs"
          role="note"
        >
          <TriangleExclamationPoint className="mt-px size-3.5 shrink-0" aria-hidden />
          {w}
        </p>
      ))}
      {response ? (
        <Tabs value={tab} onValueChange={setTab} className="flex min-h-0 flex-1 flex-col">
          <TabsList className="shrink-0 px-2">
            <TabsTrigger value="body">Body</TabsTrigger>
            <TabsTrigger value="headers">Headers ({response.headers.length})</TabsTrigger>
            <TabsTrigger value="cookies">
              Cookies{cookies.length ? ` (${cookies.length})` : ""}
            </TabsTrigger>
            <TabsTrigger value="request">Sent</TabsTrigger>
          </TabsList>
          <TabsContent value="body" className="min-h-0 flex-1">
            <Body key={result.send_id} response={response} sendId={result.send_id} />
          </TabsContent>
          <TabsContent value="headers" className="min-h-0 flex-1 overflow-auto">
            <HeadersTable headers={response.headers} label="Response headers" />
          </TabsContent>
          <TabsContent value="cookies" className="min-h-0 flex-1 overflow-auto">
            {cookies.length ? (
              <table className="w-full border-collapse text-sm" aria-label="Cookies set">
                <tbody>
                  {cookies.map((c, i) => (
                    // biome-ignore lint/suspicious/noArrayIndexKey: a response can set one name twice
                    <tr key={`${c.name}-${i}`} className="border-line border-b">
                      <td className="w-[30%] px-2 py-1 font-mono">{c.name}</td>
                      <td className="px-2 py-1 font-mono text-muted text-xs">{c.attributes}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="p-3 text-muted text-sm">The response set no cookies.</p>
            )}
          </TabsContent>
          <TabsContent value="request" className="min-h-0 flex-1 overflow-auto">
            {result.request ? (
              <div className="flex flex-col">
                <p className="break-all px-2 py-1.5 font-mono text-sm">
                  {result.request.method} {result.request.url}
                </p>
                <HeadersTable headers={result.request.headers} label="Sent headers" />
                {result.request.body ? (
                  <pre className="whitespace-pre-wrap break-all p-2 font-mono text-xs">
                    {result.request.body}
                  </pre>
                ) : null}
              </div>
            ) : null}
          </TabsContent>
        </Tabs>
      ) : null}
    </section>
  );
}
