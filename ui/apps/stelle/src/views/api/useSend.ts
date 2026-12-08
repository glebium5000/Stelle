import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { ApiError, callAction } from "../../api/client";
import { isDirty, type RequestTab, useRequests } from "../../requests/store";
import type { SendOut } from "../../requests/types";

const POLL_MS = 250;

function failed(error: unknown): SendOut {
  const info =
    error instanceof ApiError
      ? { code: error.code, message: error.message }
      : { code: "internal_error", message: error instanceof Error ? error.message : String(error) };
  return {
    status: "failed",
    send_id: "",
    elapsed_seconds: 0,
    request: null,
    response: null,
    timing: null,
    redirects: [],
    uses: [],
    warnings: [],
    error: info,
    note: null,
  };
}

const sleep = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

/** Send a tab's request and follow it until it's done, failed or cancelled. */
export function useSend() {
  const client = useQueryClient();

  const send = useCallback(
    async (tab: RequestTab, environment: string | null) => {
      const { setTab } = useRequests.getState();
      setTab(tab.key, { sendingId: "starting", result: null, problem: null });
      try {
        let out =
          tab.path && !isDirty(tab)
            ? await callAction<SendOut>("api_send_saved", {
                request: tab.path,
                environment,
                wait_seconds: 0.5,
              })
            : await callAction<SendOut>("api_send", {
                request: tab.draft,
                collection: tab.collection,
                environment: tab.collection ? environment : null,
                wait_seconds: 0.5,
              });
        setTab(tab.key, { sendingId: out.send_id });
        while (out.status === "running") {
          await sleep(POLL_MS);
          const still = useRequests.getState().tabs.find((t) => t.key === tab.key);
          if (!still || still.sendingId !== out.send_id) return;
          out = await callAction<SendOut>("api_send_status", { send_id: out.send_id });
        }
        setTab(tab.key, { sendingId: null, result: out });
      } catch (error) {
        setTab(tab.key, { sendingId: null, result: failed(error) });
      } finally {
        void client.invalidateQueries({ queryKey: ["api", "history"] });
        void client.invalidateQueries({ queryKey: ["api", "cookies"] });
        void client.invalidateQueries({ queryKey: ["api", "token"] });
      }
    },
    [client],
  );

  const cancel = useCallback(async (tab: RequestTab) => {
    const id = tab.sendingId;
    if (!id || id === "starting") return;
    const out = await callAction<SendOut>("api_cancel_send", { send_id: id });
    useRequests.getState().setTab(tab.key, { sendingId: null, result: out });
  }, []);

  return { send, cancel };
}
