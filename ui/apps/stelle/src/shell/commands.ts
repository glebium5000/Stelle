import { useEffect } from "react";
import { create } from "zustand";

export type Shortcut = { mod?: boolean; alt?: boolean; shift?: boolean; code: string };

export type AppCommand = {
  id: string;
  label: string;
  group: string;
  shortcut?: Shortcut;
  run: () => void;
  disabled?: boolean;
};

const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

const KEY_LABELS: Record<string, string> = {
  Enter: "Enter",
  Escape: "Esc",
  Period: ".",
  Slash: "/",
  BracketLeft: "[",
  BracketRight: "]",
  Comma: ",",
};

/** Keys to show for a shortcut, in the platform's terms: ⌘ and ⌥ on a Mac, Ctrl and Alt elsewhere. */
export function shortcutKeys(s: Shortcut): string[] {
  const keys: string[] = [];
  if (s.mod) keys.push(isMac ? "⌘" : "Ctrl");
  if (s.alt) keys.push(isMac ? "⌥" : "Alt");
  if (s.shift) keys.push("Shift");
  keys.push(KEY_LABELS[s.code] ?? s.code.replace(/^Key|^Digit/, ""));
  return keys;
}

export function matches(event: KeyboardEvent, s: Shortcut): boolean {
  const mod = isMac ? event.metaKey : event.ctrlKey;
  return (
    event.code === s.code &&
    Boolean(s.mod) === mod &&
    Boolean(s.alt) === event.altKey &&
    Boolean(s.shift) === event.shiftKey
  );
}

type Registry = {
  commands: Record<string, AppCommand>;
  paletteOpen: boolean;
  setPaletteOpen: (open: boolean) => void;
  add: (commands: AppCommand[]) => void;
  remove: (ids: string[]) => void;
};

export const useCommandRegistry = create<Registry>()((set) => ({
  commands: {},
  paletteOpen: false,
  setPaletteOpen: (open) => set({ paletteOpen: open }),
  add: (commands) =>
    set((s) => {
      const next = { ...s.commands };
      for (const c of commands) next[c.id] = c;
      return { commands: next };
    }),
  remove: (ids) =>
    set((s) => {
      const next = { ...s.commands };
      for (const id of ids) delete next[id];
      return { commands: next };
    }),
}));

/** Register commands while a component is mounted. They show in the palette and get their shortcuts. */
export function useCommands(commands: AppCommand[]): void {
  const add = useCommandRegistry((s) => s.add);
  const remove = useCommandRegistry((s) => s.remove);
  useEffect(() => {
    add(commands);
    return () => remove(commands.map((c) => c.id));
  }, [commands, add, remove]);
}

/** One window listener runs whichever command's shortcut was pressed. */
export function useShortcutListener(): void {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.repeat) return;
      const { commands } = useCommandRegistry.getState();
      for (const command of Object.values(commands)) {
        if (command.shortcut && !command.disabled && matches(event, command.shortcut)) {
          event.preventDefault();
          command.run();
          return;
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
