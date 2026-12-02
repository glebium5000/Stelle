import {
  Button,
  ChevronLeft,
  ChevronRight,
  cn,
  formatCount,
  Input,
  Label,
  LoaderCircle,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  ShieldCheck,
} from "@stelle/ui";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, getJson } from "../../api/client";
import type { AuditEntry, AuditPage, VerifyResult } from "../../api/types";
import { formatTime, JsonBlock } from "../common/JsonBlock";

export const AUDIT_PAGE_SIZE = 50;
const ANY = "__any";

export type AuditFilters = { since: string; until: string; tool: string; actor: string };

/** The query string for a page: dates are whole local days, sent as UTC instants. */
export function auditQuery(filters: AuditFilters, offset: number): string {
  const params = new URLSearchParams({ offset: String(offset), limit: String(AUDIT_PAGE_SIZE) });
  if (filters.since) params.set("since", new Date(`${filters.since}T00:00:00`).toISOString());
  if (filters.until) params.set("until", new Date(`${filters.until}T23:59:59.999`).toISOString());
  if (filters.tool) params.set("tool", filters.tool);
  if (filters.actor) params.set("actor", filters.actor);
  return params.toString();
}

function decision(entry: AuditEntry): string {
  if (entry.approval === "not_required") return "not required";
  const value = entry.approval.decision;
  return typeof value === "string" ? value.replaceAll("_", " ") : "unknown";
}

function outcome(entry: AuditEntry): string {
  const status = entry.result.status;
  if (status === "error" && typeof entry.result.code === "string") return entry.result.code;
  return typeof status === "string" ? status : "";
}

function VerifyChain() {
  const [checking, setChecking] = useState(false);
  const [result, setResult] = useState<VerifyResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const verify = async () => {
    setChecking(true);
    setError(null);
    try {
      setResult(await getJson<VerifyResult>("/api/audit/verify"));
    } catch (e) {
      setResult(null);
      setError(e instanceof ApiError ? e.message : "Couldn't check the audit log. Try again.");
    } finally {
      setChecking(false);
    }
  };

  return (
    <div className="ml-auto flex items-center gap-2" aria-live="polite">
      {error ? <span className="text-danger text-xs">{error}</span> : null}
      {result?.ok ? (
        <span className="text-success text-xs" data-testid="verify-result">
          Chain intact, {formatCount(result.entries)} {result.entries === 1 ? "entry" : "entries"}
        </span>
      ) : result ? (
        <span className="text-danger text-xs" role="alert" data-testid="verify-result">
          Line {result.line} is broken: {result.reason}.
        </span>
      ) : null}
      <Button size="sm" onClick={() => void verify()} disabled={checking}>
        {checking ? <LoaderCircle className="animate-spin" /> : <ShieldCheck />} Verify chain
      </Button>
    </div>
  );
}

function Details({ entry }: { entry: AuditEntry }) {
  const hashes = Object.entries(entry.hashes);
  return (
    <div className="flex flex-col gap-3 p-3 text-sm" data-testid="audit-details">
      <div>
        <h2 className="font-medium">{entry.tool}</h2>
        <p className="text-muted text-xs">
          {entry.actor} on <span className="tabular">{formatTime(entry.ts)}</span>
          {entry.action_class ? `, ${entry.action_class}` : ""}
        </p>
      </div>
      <section>
        <h3 className="mb-1 text-faint text-xs">Arguments as logged</h3>
        <JsonBlock value={entry.args} label="Arguments" />
      </section>
      <section>
        <h3 className="mb-1 text-faint text-xs">Approval</h3>
        {entry.approval === "not_required" ? (
          <p className="text-xs">Not required.</p>
        ) : (
          <JsonBlock value={entry.approval} label="Approval" />
        )}
      </section>
      <section>
        <h3 className="mb-1 text-faint text-xs">Result</h3>
        <JsonBlock value={entry.result} label="Result" />
      </section>
      <section>
        <h3 className="mb-1 text-faint text-xs">File hashes</h3>
        {hashes.length ? (
          <dl className="flex flex-col gap-1 text-xs">
            {hashes.map(([file, hash]) => (
              <div key={file}>
                <dt>{file}</dt>
                <dd className="break-all font-mono text-faint">{hash}</dd>
              </div>
            ))}
          </dl>
        ) : (
          <p className="text-muted text-xs">No file hashes were logged.</p>
        )}
      </section>
      <section>
        <h3 className="mb-1 text-faint text-xs">Chain</h3>
        <dl className="flex flex-col gap-1 text-xs">
          <div>
            <dt>This entry</dt>
            <dd className="break-all font-mono text-faint">{entry.hash}</dd>
          </div>
          <div>
            <dt>The one before</dt>
            <dd className="break-all font-mono text-faint">{entry.prev_hash}</dd>
          </div>
        </dl>
      </section>
    </div>
  );
}

function FilterSelect({
  label,
  value,
  options,
  any,
  onChange,
}: {
  label: string;
  value: string;
  options: string[];
  any: string;
  onChange: (value: string) => void;
}) {
  return (
    <Select value={value || ANY} onValueChange={(v) => onChange(v === ANY ? "" : v)}>
      <SelectTrigger aria-label={label} className="h-7 w-48">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ANY}>{any}</SelectItem>
        {options.map((o) => (
          <SelectItem key={o} value={o}>
            {o}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

export function AuditView() {
  const [filters, setFilters] = useState<AuditFilters>({
    since: "",
    until: "",
    tool: "",
    actor: "",
  });
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const page = useQuery({
    queryKey: ["audit", filters, offset],
    queryFn: ({ signal }) =>
      getJson<AuditPage>(`/api/audit/entries?${auditQuery(filters, offset)}`, signal),
    placeholderData: keepPreviousData,
    refetchInterval: 5000,
  });
  const change = (next: Partial<AuditFilters>) => {
    setFilters((f) => ({ ...f, ...next }));
    setOffset(0);
  };
  const data = page.data;
  const entries = data?.entries ?? [];
  const chosen = entries.find((e) => e.hash === selected) ?? null;
  const last = data ? Math.min(offset + entries.length, data.total) : 0;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex h-10 shrink-0 items-center gap-2 border-line border-b bg-raised px-4">
        <h1 className="font-semibold text-base">Audit log</h1>
        <span className="text-muted text-sm">
          What MCP clients did, and every approval decision
        </span>
        <VerifyChain />
      </header>
      <div className="flex shrink-0 flex-wrap items-center gap-3 border-line border-b px-4 py-2">
        <Label className="flex items-center gap-1.5 text-muted text-xs">
          From
          <Input
            type="date"
            className="h-7 w-36"
            value={filters.since}
            onChange={(e) => change({ since: e.target.value })}
          />
        </Label>
        <Label className="flex items-center gap-1.5 text-muted text-xs">
          To
          <Input
            type="date"
            className="h-7 w-36"
            value={filters.until}
            onChange={(e) => change({ until: e.target.value })}
          />
        </Label>
        <FilterSelect
          label="Action"
          value={filters.tool}
          options={data?.tools ?? []}
          any="Any action"
          onChange={(tool) => change({ tool })}
        />
        <FilterSelect
          label="Actor"
          value={filters.actor}
          options={data?.actors ?? []}
          any="Anyone"
          onChange={(actor) => change({ actor })}
        />
        <div className="ml-auto flex items-center gap-1.5">
          <span className="tabular text-muted text-xs" data-testid="audit-range">
            {data && data.total > 0
              ? `${formatCount(offset + 1)} to ${formatCount(last)} of ${formatCount(data.total)}`
              : ""}
          </span>
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label="Newer entries"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - AUDIT_PAGE_SIZE))}
          >
            <ChevronLeft />
          </Button>
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label="Older entries"
            disabled={!data || last >= data.total}
            onClick={() => setOffset(offset + AUDIT_PAGE_SIZE)}
          >
            <ChevronRight />
          </Button>
        </div>
      </div>
      <div className="flex min-h-0 flex-1">
        <div className="min-h-0 min-w-0 flex-1 overflow-auto bg-surface">
          {page.error ? (
            <p className="px-4 py-3 text-danger text-sm" role="alert">
              {page.error.message}
            </p>
          ) : page.isPending ? (
            <p className="px-4 py-3 text-muted text-sm">Loading the audit log.</p>
          ) : entries.length === 0 ? (
            <p className="px-4 py-3 text-muted text-sm">
              {data?.total === 0 && !Object.values(filters).some(Boolean)
                ? "Nothing logged yet. Calls from MCP clients and approval decisions show up here."
                : "No entries match these filters."}
            </p>
          ) : (
            <table className="w-full border-collapse text-sm" aria-label="Audit entries">
              <thead className="sticky top-0 bg-raised">
                <tr className="border-line border-b text-left text-muted text-xs">
                  <th className="px-4 py-1.5 font-medium">Time</th>
                  <th className="px-2 py-1.5 font-medium">Actor</th>
                  <th className="px-2 py-1.5 font-medium">Action</th>
                  <th className="px-2 py-1.5 font-medium">Class</th>
                  <th className="px-2 py-1.5 font-medium">Approval</th>
                  <th className="px-2 py-1.5 font-medium">Result</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((e, i) => (
                  <tr
                    key={e.hash}
                    tabIndex={0}
                    aria-current={e.hash === selected ? true : undefined}
                    onClick={() => setSelected(e.hash)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        setSelected(e.hash);
                      }
                    }}
                    className={cn(
                      "h-6 cursor-default outline-none focus-visible:bg-accent-soft",
                      // Green-bar banding, as in the results grid: three rows plain, three tinted.
                      i % 6 >= 3 && "bg-band",
                      e.hash === selected && "bg-accent-soft",
                    )}
                  >
                    <td className="tabular whitespace-nowrap px-4 text-muted">
                      {formatTime(e.ts)}
                    </td>
                    <td className="px-2">{e.actor}</td>
                    <td className="px-2 font-mono text-xs">{e.tool}</td>
                    <td className="px-2 text-muted">{e.action_class ?? ""}</td>
                    <td className="px-2 text-muted">{decision(e)}</td>
                    <td
                      className={cn(
                        "px-2",
                        e.result.status === "error" ? "text-danger" : "text-muted",
                      )}
                    >
                      {outcome(e)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        <aside
          aria-label="Entry details"
          className="w-96 shrink-0 overflow-auto border-line border-l bg-raised"
        >
          {chosen ? (
            <Details entry={chosen} />
          ) : (
            <p className="p-3 text-muted text-sm">Pick an entry to see its details.</p>
          )}
        </aside>
      </div>
    </div>
  );
}
