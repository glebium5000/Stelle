import { useCallback, useEffect, useState } from "react";

export type Route = "data" | "approvals";

function current(): Route {
  return window.location.pathname.startsWith("/approvals") ? "approvals" : "data";
}

/** Two screens don't need a router library. The server answers every path with the app. */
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
