import {
  Badge,
  formatCount,
  formatDuration,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@stelle/ui";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useDeferredValue, useState } from "react";
import { callAction } from "../../api/client";
import type { HistoryOut, HistoryStatus } from "../../api/types";
import { HISTORY_KEY } from "./useRunner";

const TONE: Record<HistoryStatus, "success" | "danger" | "warning" | "neutral"> = {
  done: "success",
  failed: "danger",
  cancelled: "warning",
  refused: "danger",
};

const STATUS_FILTERS = ["all", "done", "failed", "cancelled", "refused"] as const;

function when(iso: string): string {
  const d = new Date(iso);
  const sameDay = d.toDateString() === new Date().toDateString();
  return sameDay
    ? d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" })
    : d.toLocaleString("en-GB", {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      });
}

export function HistoryPanel({ onOpen }: { onOpen: (sql: string) => void }) {
  const [text, setText] = useState("");
  const [status, setStatus] = useState<(typeof STATUS_FILTERS)[number]>("all");
  const search = useDeferredValue(text.trim());
  const history = useQuery({
    queryKey: [...HISTORY_KEY, search, status],
    queryFn: () =>
      callAction<HistoryOut>("data_history", {
        text: search || undefined,
        status: status === "all" ? undefined : status,
        limit: 200,
      }),
    placeholderData: keepPreviousData,
  });

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 gap-1.5 border-line border-b p-2">
        <Input
          aria-label="Search history"
          placeholder="Search SQL"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <Select value={status} onValueChange={(v) => setStatus(v as typeof status)}>
          <SelectTrigger aria-label="Status" className="w-28 shrink-0">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {STATUS_FILTERS.map((s) => (
              <SelectItem key={s} value={s}>
                {s === "all" ? "Any status" : s}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        {history.error ? (
          <p className="p-3 text-danger text-sm" role="alert">
            {history.error.message}
          </p>
        ) : !history.data ? (
          <p className="p-3 text-muted text-sm">Loading history.</p>
        ) : history.data.entries.length === 0 ? (
          <p className="p-3 text-muted text-sm">
            {search || status !== "all" ? "No query matches." : "Queries you run show up here."}
          </p>
        ) : (
          <ul aria-label="Query history">
            {history.data.entries.map((entry) => (
              <li key={entry.id}>
                <button
                  type="button"
                  onClick={() => onOpen(entry.sql)}
                  title="Open in a new editor tab"
                  className="flex w-full flex-col gap-1 border-line border-b px-2.5 py-2 text-left hover:bg-sunken focus-visible:bg-accent-soft"
                >
                  <code className="line-clamp-2 break-all font-mono text-fg text-xs">
                    {entry.sql}
                  </code>
                  <span className="tabular flex items-center gap-2 text-faint text-xs">
                    <Badge tone={TONE[entry.status]}>{entry.status}</Badge>
                    {entry.row_count === null ? null : (
                      <span>{formatCount(entry.row_count)} rows</span>
                    )}
                    <span>{formatDuration(entry.duration_ms / 1000)}</span>
                    {entry.actor !== "ui" ? <span>{entry.actor}</span> : null}
                    <span className="ml-auto">{when(entry.started_at)}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      {history.data && history.data.total > history.data.entries.length ? (
        <p className="tabular shrink-0 border-line border-t px-2.5 py-1 text-faint text-xs">
          Showing {formatCount(history.data.entries.length)} of {formatCount(history.data.total)}.
          Search to narrow it down.
        </p>
      ) : null}
    </div>
  );
}
