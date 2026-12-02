import { useCallback, useEffect, useState } from "react";

export const ROUTES = ["data", "approvals", "audit"] as const;
export type Route = (typeof ROUTES)[number];

function current(): Route {
  const first = window.location.pathname.split("/")[1] ?? "";
  return (ROUTES as readonly string[]).includes(first) ? (first as Route) : "data";
}

/** Three screens don't need a router library. The server answers every path with the app. */
export function useRoute(): [Route, (route: Route) => void] {
  const [route, setRoute] = useState<Route>(current);
  useEffect(() => {
    const onPop = () => setRoute(current());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  const go = useCallback((next: Route) => {
    if (current() !== next) window.history.pushState(null, "", `/${next}`);
    setRoute(next);
  }, []);
  return [route, go];
}
