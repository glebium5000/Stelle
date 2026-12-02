import { useEffect, useState, useSyncExternalStore } from "react";
import { closeNotebook } from "../../notebooks/api";
import { NotebookSession, type SessionState } from "../../notebooks/session";

const EMPTY: SessionState = { view: null, error: null, drafts: new Map(), starting: false };
const noop = () => () => {};

/** The open notebook's session, made when the screen shows it and closed when it leaves. */
export function useNotebookSession(name: string): {
  session: NotebookSession | null;
  state: SessionState;
} {
  const [session, setSession] = useState<NotebookSession | null>(null);

  useEffect(() => {
    const next = new NotebookSession(name);
    setSession(next);
    next.start();
    const onLeave = () => closeNotebook(name);
    window.addEventListener("pagehide", onLeave);
    return () => {
      window.removeEventListener("pagehide", onLeave);
      next.dispose();
    };
  }, [name]);

  const current = session?.name === name ? session : null;
  const state = useSyncExternalStore(
    current ? current.subscribe : noop,
    current ? current.getState : () => EMPTY,
  );
  return { session: current, state };
}
