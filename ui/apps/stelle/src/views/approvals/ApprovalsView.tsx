import { Badge, Button, Check, cn, formatCount, Label, Switch, toast, X } from "@stelle/ui";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, deleteJson, sendJson } from "../../api/client";
import type { ActionClass, Allowances, Approval } from "../../api/types";
import { formatTime, JsonBlock } from "../common/JsonBlock";
import { CellPreview, hasCellPreview } from "./CellPreview";
import {
  ALLOWANCES_KEY,
  APPROVALS_KEY,
  sortApprovals,
  useAllowances,
  useApprovals,
} from "./useApprovals";

const CLASS_TONE: Record<ActionClass, "neutral" | "warning" | "danger"> = {
  read: "neutral",
  write: "warning",
  network: "warning",
  destructive: "danger",
};

const ALLOWABLE: { cls: ActionClass; label: string; detail: string }[] = [
  {
    cls: "write",
    label: "Write",
    detail:
      "Import files, create tables, export results, change SQL cells and charts and run SQL cells without asking. Python cells always ask.",
  },
  {
    cls: "network",
    label: "Network",
    detail: "Attach databases without asking.",
  },
];

function message(error: unknown): string {
  return error instanceof ApiError ? error.message : "Something went wrong. Try again.";
}

function SessionAllowances() {
  const queryClient = useQueryClient();
  const allowances = useAllowances();
  const [busy, setBusy] = useState<ActionClass | null>(null);
  const allowed = new Set(allowances.data?.allowed ?? []);

  const toggle = async (cls: ActionClass, on: boolean) => {
    setBusy(cls);
    try {
      const next = on
        ? await sendJson<Allowances>("POST", "/api/allowances", { action_class: cls })
        : await deleteJson<Allowances>(`/api/allowances?action_class=${cls}`);
      queryClient.setQueryData(ALLOWANCES_KEY, next);
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(null);
    }
  };

  return (
    <section
      aria-labelledby="allowances-title"
      className="shrink-0 border-line border-b bg-raised px-4 py-3"
    >
      <h2 id="allowances-title" className="font-medium text-sm">
        Allow for this session
      </h2>
      <p className="mt-0.5 max-w-[72ch] text-muted text-xs">
        MCP clients can run these without asking until the Stelle server stops. Removing a source or
        anything else destructive always asks. Each change goes in the audit log.
      </p>
      <div className="mt-2 flex flex-wrap gap-x-8 gap-y-2">
        {ALLOWABLE.map(({ cls, label, detail }) => (
          <div key={cls} className="flex items-start gap-2">
            <Switch
              id={`allow-${cls}`}
              className="mt-0.5"
              checked={allowed.has(cls)}
              disabled={allowances.isPending || busy !== null}
              onCheckedChange={(on) => void toggle(cls, on)}
            />
            <div>
              <Label htmlFor={`allow-${cls}`} className="font-medium text-sm">
                {label}
              </Label>
              <p className="text-muted text-xs">{detail}</p>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

function Outcome({ approval }: { approval: Approval }) {
  if (approval.status === "rejected") {
    return (
      <p className="text-muted text-xs">
        Rejected by {approval.decided_by}
        {approval.decided_at ? ` on ${formatTime(approval.decided_at)}` : ""}. Nothing ran.
      </p>
    );
  }
  return (
    <div className="flex flex-col gap-1">
      <p className="text-muted text-xs">
        Approved by {approval.decided_by}
        {approval.decided_at ? ` on ${formatTime(approval.decided_at)}` : ""}.
      </p>
      {approval.error ? (
        <div role="alert" className="text-danger text-xs">
          <p>{approval.error.message}</p>
          <p className="mt-0.5 text-faint">Error code: {approval.error.code}</p>
        </div>
      ) : approval.result ? (
        <JsonBlock value={approval.result} label={`Result of ${approval.id}`} />
      ) : (
        <p className="text-muted text-xs">Running.</p>
      )}
    </div>
  );
}

function ApprovalItem({ approval }: { approval: Approval }) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);
  const pending = approval.status === "pending";

  const decide = async (decision: "approve" | "reject") => {
    setBusy(decision);
    try {
      const decided = await sendJson<Approval>("POST", `/api/approvals/${approval.id}/${decision}`);
      queryClient.setQueryData<Approval[]>(APPROVALS_KEY, (list) =>
        list?.map((a) => (a.id === decided.id ? decided : a)),
      );
      if (decided.error) toast.error(`${approval.action} failed: ${decided.error.message}`);
      else toast.success(decision === "approve" ? "Approved and run" : "Rejected");
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(null);
      void queryClient.invalidateQueries({ queryKey: APPROVALS_KEY });
    }
  };

  return (
    <li
      aria-label={approval.summary}
      data-testid={`approval-${approval.id}`}
      className={cn("flex gap-4 border-line border-b px-4 py-3", pending && "bg-surface")}
    >
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={CLASS_TONE[approval.action_class]}>{approval.action_class}</Badge>
          <span className="font-mono text-faint text-xs">{approval.action}</span>
          <span className="text-faint text-xs">
            asked by <span className="text-muted">{approval.actor}</span> on{" "}
            <span className="tabular">{formatTime(approval.created_at)}</span>
          </span>
        </div>
        <p className={cn("text-sm", pending ? "font-medium" : "text-muted")}>{approval.summary}</p>
        {hasCellPreview(approval) ? <CellPreview approval={approval} /> : null}
        {pending && !hasCellPreview(approval) ? (
          <JsonBlock value={approval.args} label={`Arguments of ${approval.id}`} />
        ) : (
          <details className="text-xs">
            <summary className="cursor-default text-muted hover:text-fg">Arguments</summary>
            <JsonBlock
              value={approval.args}
              label={`Arguments of ${approval.id}`}
              className="mt-1"
            />
          </details>
        )}
        {approval.args_held_in_memory && pending ? (
          <p className="text-warning text-xs">
            A password or token in this request is kept only in the server's memory. If Stelle
            restarts first, approving fails and the client has to ask again.
          </p>
        ) : null}
        {pending ? null : <Outcome approval={approval} />}
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1.5">
        {pending ? (
          <>
            <Button
              size="sm"
              variant="primary"
              disabled={busy !== null}
              onClick={() => void decide("approve")}
            >
              <Check /> Approve
            </Button>
            <Button size="sm" disabled={busy !== null} onClick={() => void decide("reject")}>
              <X /> Reject
            </Button>
          </>
        ) : (
          <Badge tone={approval.status === "approved" ? "success" : "neutral"}>
            {approval.status}
          </Badge>
        )}
      </div>
    </li>
  );
}

export function ApprovalsView() {
  const approvals = useApprovals();
  const list = sortApprovals(approvals.data ?? []);
  const waiting = list.filter((a) => a.status === "pending").length;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex h-10 shrink-0 items-center gap-2 border-line border-b bg-raised px-4">
        <h1 className="font-semibold text-base">Approvals</h1>
        <span className="tabular text-muted text-sm" data-testid="approvals-waiting">
          {formatCount(waiting)} waiting
        </span>
      </header>
      <SessionAllowances />
      <div className="min-h-0 flex-1 overflow-auto">
        {approvals.error ? (
          <p className="px-4 py-3 text-danger text-sm" role="alert">
            {approvals.error.message}
          </p>
        ) : approvals.isPending ? (
          <p className="px-4 py-3 text-muted text-sm">Loading approvals.</p>
        ) : list.length === 0 ? (
          <p className="px-4 py-3 text-muted text-sm">
            Nothing has been asked yet. When an MCP client asks for a change, it shows up here.
          </p>
        ) : (
          <ul aria-label="Approval requests" className="max-w-5xl">
            {list.map((a) => (
              <ApprovalItem key={a.id} approval={a} />
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
