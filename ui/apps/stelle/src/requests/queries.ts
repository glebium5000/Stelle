import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { callAction, getJson, sendJson } from "../api/client";
import { normalise } from "./draft";
import type {
  CookiesOut,
  HistoryOut,
  ListCollectionsOut,
  ListEnvironmentsOut,
  ReadRequestOut,
  RequestDef,
  TokenStatus,
  TreeChange,
} from "./types";

export const keys = {
  collections: ["api", "collections"] as const,
  environments: (collection: string) => ["api", "environments", collection] as const,
  history: (filters: object) => ["api", "history", filters] as const,
  hosts: ["api", "secret-hosts"] as const,
  secrets: ["secrets"] as const,
  cookies: (collection: string, environment: string | null) =>
    ["api", "cookies", collection, environment] as const,
  token: (path: string, environment: string | null) => ["api", "token", path, environment] as const,
};

export function useCollections() {
  return useQuery({
    queryKey: keys.collections,
    queryFn: () => callAction<ListCollectionsOut>("api_list_collections"),
  });
}

export function useEnvironments(collection: string | null) {
  return useQuery({
    queryKey: keys.environments(collection ?? ""),
    queryFn: () => callAction<ListEnvironmentsOut>("api_list_environments", { collection }),
    enabled: collection !== null,
  });
}

export async function readRequest(
  path: string,
  environment: string | null,
): Promise<ReadRequestOut & { definition: RequestDef }> {
  const out = await callAction<ReadRequestOut>("api_read_request", {
    request: path,
    environment,
  });
  return { ...out, definition: normalise(out.request) };
}

/** Run a tree action and refresh what it can change. */
export function useTreeAction() {
  const client = useQueryClient();
  return useCallback(
    async (name: string, args: object): Promise<TreeChange> => {
      const out = await callAction<TreeChange>(name, args);
      await client.invalidateQueries({ queryKey: ["api"] });
      return out;
    },
    [client],
  );
}

export function useSecretHosts() {
  return useQuery({
    queryKey: keys.hosts,
    queryFn: () => getJson<{ hosts: Record<string, string[]> }>("/api/secret-hosts"),
  });
}

export async function setSecretHosts(name: string, hosts: string[]) {
  return sendJson<{ hosts: Record<string, string[]> }>(
    "PUT",
    `/api/secret-hosts/${encodeURIComponent(name)}`,
    { hosts },
  );
}

export function useSecretNames() {
  return useQuery({
    queryKey: keys.secrets,
    queryFn: () => getJson<{ names: string[] }>("/api/secrets"),
  });
}

export async function setSecretValue(name: string, value: string) {
  return sendJson<{ name: string; reference: string }>(
    "PUT",
    `/api/secrets/${encodeURIComponent(name)}`,
    { value },
  );
}

export function useHistory(filters: {
  url?: string;
  method?: string;
  status?: number;
  since?: string;
}) {
  return useQuery({
    queryKey: keys.history(filters),
    queryFn: () => callAction<HistoryOut>("api_history", { ...filters, limit: 200 }),
  });
}

export function useCookies(collection: string | null, environment: string | null) {
  return useQuery({
    queryKey: keys.cookies(collection ?? "", environment),
    queryFn: () => callAction<CookiesOut>("api_list_cookies", { collection, environment }),
    enabled: collection !== null,
  });
}

export function useTokenStatus(path: string | null, environment: string | null, enabled: boolean) {
  return useQuery({
    queryKey: keys.token(path ?? "", environment),
    queryFn: () => {
      const params = new URLSearchParams({ request: path ?? "" });
      if (environment) params.set("environment", environment);
      return getJson<TokenStatus>(`/api/oauth/token-status?${params}`);
    },
    enabled: enabled && path !== null,
  });
}
