import { useQuery } from "@tanstack/react-query";
import { getJson } from "../../api/client";
import type { Allowances, Approval } from "../../api/types";

export const APPROVALS_KEY = ["approvals"] as const;
export const ALLOWANCES_KEY = ["allowances"] as const;

/** How often the approvals list is checked, so a new request shows within a few seconds. */
export const APPROVALS_POLL_MS = 2000;

/** Every approval, pending and decided, checked every two seconds. */
export function useApprovals() {
  return useQuery({
    queryKey: APPROVALS_KEY,
    queryFn: ({ signal }) => getJson<Approval[]>("/api/approvals", signal),
    refetchInterval: APPROVALS_POLL_MS,
    refetchIntervalInBackground: true,
  });
}

export function useAllowances() {
  return useQuery({
    queryKey: ALLOWANCES_KEY,
    queryFn: ({ signal }) => getJson<Allowances>("/api/allowances", signal),
  });
}

/** Pending ones first, newest at the top, then decided ones, most recently decided first. */
export function sortApprovals(approvals: Approval[]): Approval[] {
  const time = (a: Approval) => Date.parse(a.decided_at ?? a.created_at);
  const pending = approvals
    .filter((a) => a.status === "pending")
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  const decided = approvals.filter((a) => a.status !== "pending").sort((a, b) => time(b) - time(a));
  return [...pending, ...decided];
}

/** Approvals in `next` that are pending and weren't in `seen`. */
export function newlyPending(seen: ReadonlySet<string>, next: Approval[]): Approval[] {
  return next.filter((a) => a.status === "pending" && !seen.has(a.id));
}
