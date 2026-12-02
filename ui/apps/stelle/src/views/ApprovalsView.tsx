import { Badge, formatCount } from "@stelle/ui";
import type { Approval } from "../api/types";

/** Pending approvals, read-only. Approve or reject them with the stelle command for now. */
export function ApprovalsView({
  approvals,
  loading,
  error,
}: {
  approvals: Approval[];
  loading: boolean;
  error: Error | null;
}) {
  return (
    <div className="flex h-full flex-col">
      <header className="flex h-10 shrink-0 items-center gap-2 border-line border-b bg-raised px-4">
        <h1 className="font-semibold text-base">Approvals</h1>
        <span className="tabular text-muted text-sm">{formatCount(approvals.length)} waiting</span>
      </header>
      <div className="min-h-0 flex-1 overflow-auto px-4 py-3">
        {error ? (
          <p className="text-danger text-sm" role="alert">
            {error.message}
          </p>
        ) : loading ? (
          <p className="text-muted text-sm">Loading approvals.</p>
        ) : approvals.length === 0 ? (
          <p className="text-muted text-sm">
            Nothing is waiting. When an MCP client asks for a change, it shows up here.
          </p>
        ) : (
          <>
            <p className="mb-3 max-w-[72ch] text-muted text-sm">
              Approve or reject each one in a terminal with{" "}
              <code className="font-mono text-fg text-xs">stelle approvals approve &lt;id&gt;</code>{" "}
              or{" "}
              <code className="font-mono text-fg text-xs">stelle approvals reject &lt;id&gt;</code>.
            </p>
            <table className="w-full max-w-5xl border-collapse text-sm">
              <thead>
                <tr className="border-line border-b text-left text-muted text-xs">
                  <th className="py-1.5 pr-4 font-medium">Id</th>
                  <th className="py-1.5 pr-4 font-medium">What it does</th>
                  <th className="py-1.5 pr-4 font-medium">Class</th>
                  <th className="py-1.5 pr-4 font-medium">Asked by</th>
                  <th className="py-1.5 font-medium">When</th>
                </tr>
              </thead>
              <tbody>
                {approvals.map((a) => (
                  <tr key={a.id} className="border-line border-b align-top">
                    <td className="py-2 pr-4 font-mono text-xs">{a.id}</td>
                    <td className="py-2 pr-4">
                      <div>{a.summary}</div>
                      <div className="text-faint text-xs">{a.action}</div>
                    </td>
                    <td className="py-2 pr-4">
                      <Badge tone={a.action_class === "destructive" ? "danger" : "warning"}>
                        {a.action_class}
                      </Badge>
                    </td>
                    <td className="py-2 pr-4 text-muted">{a.actor}</td>
                    <td className="tabular py-2 text-muted">
                      {new Date(a.created_at).toLocaleString("en-GB")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </div>
    </div>
  );
}
