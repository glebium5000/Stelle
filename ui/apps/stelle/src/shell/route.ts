import { useCallback, useEffect, useState } from "react";

export const ROUTES = ["data", "notebooks", "api", "approvals", "audit"] as const;
export type Route = (typeof ROUTES)[number];

type Place = { route: Route; rest: string | null };

function current(): Place {
  const [, first = "", second = ""] = window.location.pathname.split("/");
  const route = (ROUTES as readonly string[]).includes(first) ? (first as Route) : "data";
  let rest: string | null = null;
  if (second) {
    try {
      rest = decodeURIComponent(second);
    } catch {
      rest = null;
    }
  }
  return { route, rest };
}

function pathFor(route: Route, rest: string | null): string {
  return rest ? `/${route}/${encodeURIComponent(rest)}` : `/${route}`;
}

/**
 * A few screens don't need a router library. The server answers every path with the app.
 * `rest` is the part after the screen's name: the open notebook in `/notebooks/demo`.
 */
export function useRoute(): [Route, (route: Route, rest?: string | null) => void, string | null] {
  const [place, setPlace] = useState<Place>(current);
  useEffect(() => {
    const onPop = () => setPlace(current());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  const go = useCallback((route: Route, rest: string | null = null) => {
    const now = current();
    if (now.route !== route || now.rest !== rest) {
      window.history.pushState(null, "", pathFor(route, rest));
    }
    setPlace({ route, rest });
  }, []);
  return [place.route, go, place.rest];
}
