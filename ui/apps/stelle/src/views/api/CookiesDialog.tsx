import {
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  toast,
} from "@stelle/ui";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, callAction } from "../../api/client";
import { useCookies } from "../../requests/queries";

/** The cookies a collection keeps for an environment. Names only: values never leave the core. */
export function CookiesDialog({
  open,
  onOpenChange,
  collection,
  environment,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  collection: string;
  environment: string | null;
}) {
  const client = useQueryClient();
  const cookies = useCookies(open ? collection : null, environment);
  const [busy, setBusy] = useState(false);
  const list = cookies.data?.cookies ?? [];

  const clear = async () => {
    setBusy(true);
    try {
      await callAction("api_clear_cookies", { collection, environment });
      await client.invalidateQueries({ queryKey: ["api", "cookies"] });
      toast.success("Cleared the cookies");
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(44rem,calc(100vw-2rem))]">
        <DialogHeader>
          <DialogTitle>Cookies</DialogTitle>
          <DialogDescription>
            What servers set for {collection}
            {environment ? ` in ${environment}` : " with no environment"}. Stelle sends them back on
            later requests. Their values aren't shown.
          </DialogDescription>
        </DialogHeader>
        <DialogBody className="max-h-[60vh] overflow-auto">
          {cookies.isPending ? (
            <p className="text-muted text-sm">Loading the cookies</p>
          ) : list.length === 0 ? (
            <p className="text-muted text-sm">No cookies yet.</p>
          ) : (
            <table className="w-full border-collapse text-sm" aria-label="Cookies">
              <thead>
                <tr className="border-line border-b text-left text-muted text-xs">
                  <th className="px-2 py-1 font-normal">Name</th>
                  <th className="px-2 py-1 font-normal">Domain</th>
                  <th className="px-2 py-1 font-normal">Path</th>
                  <th className="px-2 py-1 font-normal">Expires</th>
                  <th className="px-2 py-1 font-normal">Flags</th>
                </tr>
              </thead>
              <tbody>
                {list.map((c) => (
                  <tr key={`${c.domain}${c.path}${c.name}`} className="border-line border-b">
                    <td className="px-2 py-1 font-mono">{c.name}</td>
                    <td className="px-2 py-1 font-mono text-muted">{c.domain}</td>
                    <td className="px-2 py-1 font-mono text-muted">{c.path}</td>
                    <td className="px-2 py-1 text-muted">
                      {c.expires ? new Date(c.expires).toLocaleString() : "End of session"}
                    </td>
                    <td className="px-2 py-1 text-muted text-xs">
                      {[c.secure ? "Secure" : "", c.http_only ? "HttpOnly" : ""]
                        .filter(Boolean)
                        .join(", ")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </DialogBody>
        <DialogFooter>
          <Button variant="danger" onClick={() => void clear()} disabled={busy || !list.length}>
            Clear all
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
