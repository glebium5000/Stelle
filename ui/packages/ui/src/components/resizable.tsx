import type { ComponentProps } from "react";
import { Group, Panel, Separator } from "react-resizable-panels";
import { cn } from "../lib/cn";

export function ResizableGroup({ className, ...props }: ComponentProps<typeof Group>) {
  return <Group className={cn("h-full w-full", className)} {...props} />;
}

export const ResizablePanel = Panel;

/** A 1px line with a wider invisible grab area. Focusable; arrow keys resize. */
export function ResizableHandle({ className, ...props }: ComponentProps<typeof Separator>) {
  return (
    <Separator
      className={cn(
        "relative shrink-0 bg-line outline-none transition-colors",
        "aria-[orientation=vertical]:w-px aria-[orientation=horizontal]:h-px",
        "after:absolute after:inset-y-0 after:-left-1 after:w-2 aria-[orientation=horizontal]:after:inset-x-0 aria-[orientation=horizontal]:after:-top-1 aria-[orientation=horizontal]:after:left-0 aria-[orientation=horizontal]:after:h-2 aria-[orientation=horizontal]:after:w-full",
        "hover:bg-accent focus-visible:bg-accent data-[separator=active]:bg-accent",
        className,
      )}
      {...props}
    />
  );
}
