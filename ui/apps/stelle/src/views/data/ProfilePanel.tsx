import {
  Badge,
  Button,
  ChevronRight,
  cn,
  formatCount,
  formatDuration,
  Histogram,
  type HistogramBar,
  LoaderCircle,
  RefreshCw,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  shortType,
  Tooltip,
  TriangleExclamationPoint,
} from "@stelle/ui";
import { useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { callAction } from "../../api/client";
import type { ColumnProfile, HistogramBin, ProfileOut, SchemaTable } from "../../api/types";
import { useInspector } from "../../data/inspector";

export const profileKey = (table: string) => ["data", "profile", table] as const;

/** How often a running profile is checked, in milliseconds. */
export const PROFILE_POLL_MS = 1000;

/**
 * A table's profile. A profile still running, including one an import started, is
 * checked every second until it's done. `refresh` profiles again on the next fetch.
 */
export function useProfile(table: string | null, refreshes: number) {
  const refreshNext = useRef(false);
  const seen = useRef(refreshes);
  if (seen.current !== refreshes) {
    seen.current = refreshes;
    refreshNext.current = true;
  }
  return useQuery({
    queryKey: [...profileKey(table ?? ""), refreshes],
    queryFn: () => {
      const refresh = refreshNext.current;
      refreshNext.current = false;
      return callAction<ProfileOut>("data_profile_table", {
        table,
        wait_seconds: 0.5,
        ...(refresh ? { refresh: true } : {}),
      });
    },
    enabled: table !== null,
    staleTime: 60_000,
    refetchInterval: (query) => (query.state.data?.status === "running" ? PROFILE_POLL_MS : false),
  });
}

const number = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 2 });

const ISO_MOMENT = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(\.\d+)?$/;

/** A profile value as text. Timestamps lose the `T` and fractions, and midnight goes. */
export function show(value: unknown): string {
  if (value === null || value === undefined) return "null";
  if (typeof value === "number") return number.format(value);
  if (typeof value === "string") {
    const moment = ISO_MOMENT.exec(value);
    if (!moment) return value;
    return moment[2] === "00:00:00" ? `${moment[1]}` : `${moment[1]} ${moment[2]}`;
  }
  return String(value);
}

function percent(rate: number): string {
  if (rate === 0) return "0%";
  if (rate < 0.001) return "under 0.1%";
  if (rate > 0.999 && rate < 1) return "over 99.9%";
  return `${(rate * 100).toFixed(1).replace(/\.0$/, "")}%`;
}

function bars(bins: HistogramBin[]): HistogramBar[] {
  return bins.map((b) => ({
    count: b.count,
    label: `${show(b.start)} to ${show(b.end)}: ${formatCount(b.count)} ${b.count === 1 ? "row" : "rows"}`,
  }));
}

function Stat({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-2xs text-faint">{label}</dt>
      <dd className="tabular truncate text-xs">{children}</dd>
    </div>
  );
}

function ColumnRow({ column, rows }: { column: ColumnProfile; rows: number }) {
  const [open, setOpen] = useState(false);
  const flagged = column.flags.length > 0;
  return (
    <li className="border-line border-b px-3 py-2" data-testid={`profile-column-${column.name}`}>
      <div className="flex items-baseline gap-2">
        <h3 className="min-w-0 truncate font-medium text-sm" title={column.name}>
          {column.name}
        </h3>
        <span className="shrink-0 text-faint text-xs">{shortType(column.type)}</span>
        {flagged ? (
          <TriangleExclamationPoint
            className="ml-auto size-3.5 shrink-0 text-warning"
            aria-label={`${column.flags.length} ${column.flags.length === 1 ? "flag" : "flags"}`}
          />
        ) : null}
      </div>
      {column.histogram && column.histogram.length > 1 ? (
        <Histogram
          className="mt-1.5"
          bars={bars(column.histogram)}
          label={`Distribution of ${column.name}`}
        />
      ) : null}
      <dl className="mt-1.5 grid grid-cols-[3.5rem_4.5rem_minmax(0,1fr)_minmax(0,1fr)] gap-x-3">
        <Stat label="Null">{percent(column.null_rate)}</Stat>
        <Stat label="Distinct">
          {column.distinct_count === null
            ? "unknown"
            : `${column.distinct_approximate ? "≈" : ""}${formatCount(column.distinct_count)}`}
        </Stat>
        <Stat label="Min">
          <span title={show(column.min)}>{show(column.min)}</span>
        </Stat>
        <Stat label="Max">
          <span title={show(column.max)}>{show(column.max)}</span>
        </Stat>
      </dl>
      {flagged ? (
        <ul className="mt-1.5 flex flex-col gap-0.5">
          {column.flags.map((f) => (
            <li key={f.code} className="text-warning text-xs">
              {f.reason}
            </li>
          ))}
        </ul>
      ) : null}
      {column.top_values.length ? (
        <>
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
            className="mt-1 inline-flex items-center gap-0.5 rounded-xs text-muted text-xs hover:text-fg"
          >
            <ChevronRight className={cn("size-3 transition-transform", open && "rotate-90")} />
            Top values
          </button>
          {open ? (
            <ol className="mt-1 flex flex-col" aria-label={`Top values of ${column.name}`}>
              {column.top_values.map((v, i) => (
                <li
                  // biome-ignore lint/suspicious/noArrayIndexKey: values can repeat as text
                  key={i}
                  className="relative flex items-baseline gap-2 px-1 text-xs leading-5"
                >
                  <span
                    className="absolute inset-y-0.5 left-0 rounded-xs bg-accent-soft"
                    style={{ width: `${rows ? Math.max((v.count / rows) * 100, 0.5) : 0}%` }}
                    aria-hidden
                  />
                  <span className="relative min-w-0 flex-1 truncate">{show(v.value)}</span>
                  <span className="tabular relative shrink-0 text-muted">
                    {formatCount(v.count)}
                  </span>
                </li>
              ))}
            </ol>
          ) : null}
        </>
      ) : null}
    </li>
  );
}

function when(iso: string): string {
  return new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function ProfilePanel({ tables }: { tables: SchemaTable[] }) {
  const table = useInspector((s) => s.table);
  const refreshes = useInspector((s) => s.refreshes);
  const { showProfile, refreshProfile } = useInspector.getState();
  const query = useProfile(table, refreshes);
  const out = query.data;
  const profile = out?.profile ?? null;
  const running = out?.status === "running" || (query.isFetching && !profile);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-9 shrink-0 items-center gap-1.5 border-line border-b px-2">
        <Select value={table ?? ""} onValueChange={(t) => showProfile(t)}>
          <SelectTrigger aria-label="Table to profile" className="h-7 min-w-0 flex-1">
            <SelectValue placeholder="Pick a table" />
          </SelectTrigger>
          <SelectContent>
            {tables.map((t) => (
              <SelectItem key={t.name} value={t.name}>
                {t.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Tooltip content="Profile again">
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label="Refresh profile"
            disabled={!table || running}
            onClick={refreshProfile}
          >
            <RefreshCw />
          </Button>
        </Tooltip>
      </div>
      <div
        className="flex min-h-8 shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-line border-b px-3 py-1.5 text-xs"
        aria-live="polite"
        data-testid="profile-status"
      >
        {!table ? (
          <span className="text-muted">
            Pick a table, or use the chart button next to one in Sources.
          </span>
        ) : query.error ? (
          <span className="text-danger" role="alert">
            {query.error.message}
          </span>
        ) : running ? (
          <span className="flex items-center gap-1.5 text-muted">
            <LoaderCircle className="size-3.5 animate-spin text-accent" aria-hidden />
            Profiling {table}. This can take a while on a big table.
          </span>
        ) : out?.status === "cancelled" ? (
          <span className="text-warning">The profile was cancelled. Refresh to run it again.</span>
        ) : profile ? (
          <>
            <span>
              <span className="tabular font-medium">{formatCount(profile.row_count)}</span>{" "}
              {profile.row_count === 1 ? "row" : "rows"},{" "}
              <span className="tabular">{profile.columns.length}</span> columns
            </span>
            {out?.from_cache ? (
              <Badge>Cached from {when(profile.created_at)}</Badge>
            ) : (
              <Badge tone="success">Profiled in {formatDuration(profile.elapsed_seconds)}</Badge>
            )}
            {profile.sampled ? (
              <Badge tone="warning">Sample of {formatCount(profile.profiled_rows)} rows</Badge>
            ) : null}
          </>
        ) : null}
      </div>
      {out?.note && profile ? (
        <p className="shrink-0 border-line border-b px-3 py-1.5 text-muted text-xs">{out.note}</p>
      ) : null}
      <div className="min-h-0 flex-1 overflow-auto">
        {profile && !running ? (
          <ul aria-label={`Profile of ${profile.table}`}>
            {profile.columns.map((c) => (
              <ColumnRow key={c.name} column={c} rows={profile.profiled_rows} />
            ))}
          </ul>
        ) : null}
      </div>
    </div>
  );
}
