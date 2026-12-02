import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@stelle/ui";
import { useMemo } from "react";
import { type AppCommand, shortcutKeys, useCommandRegistry } from "./commands";

export function CommandPalette() {
  const open = useCommandRegistry((s) => s.paletteOpen);
  const setOpen = useCommandRegistry((s) => s.setPaletteOpen);
  const commands = useCommandRegistry((s) => s.commands);

  const groups = useMemo(() => {
    const byGroup = new Map<string, AppCommand[]>();
    for (const command of Object.values(commands)) {
      if (command.id === "palette.open") continue;
      const list = byGroup.get(command.group) ?? [];
      list.push(command);
      byGroup.set(command.group, list);
    }
    return [...byGroup.entries()];
  }, [commands]);

  return (
    <CommandDialog open={open} onOpenChange={setOpen} label="Commands">
      <CommandInput placeholder="Type a command" />
      <CommandList>
        <CommandEmpty>No command matches.</CommandEmpty>
        {groups.map(([group, list]) => (
          <CommandGroup key={group} heading={group}>
            {list.map((command) => (
              <CommandItem
                key={command.id}
                value={`${group} ${command.label}`}
                disabled={command.disabled}
                shortcut={command.shortcut ? shortcutKeys(command.shortcut) : undefined}
                onSelect={() => {
                  setOpen(false);
                  // Let the dialog close and hand focus back before the command moves it.
                  window.setTimeout(command.run, 0);
                }}
              >
                {command.label}
              </CommandItem>
            ))}
          </CommandGroup>
        ))}
      </CommandList>
    </CommandDialog>
  );
}
