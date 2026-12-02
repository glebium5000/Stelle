import { Toaster as Sonner, toast } from "sonner";

export { toast };

/** Mount once near the root. Toasts sit bottom right, away from the editor's Run button. */
export function Toaster({ theme }: { theme: "light" | "dark" }) {
  return (
    <Sonner
      theme={theme}
      position="bottom-right"
      // Alt+T opens a new editor tab, so toasts take Alt+N.
      hotkey={["altKey", "KeyN"]}
      gap={6}
      toastOptions={{
        unstyled: true,
        classNames: {
          toast:
            "flex w-80 items-start gap-2 rounded-md border border-line bg-raised px-3 py-2 text-fg text-sm shadow-overlay",
          title: "font-medium",
          description: "text-muted text-xs",
          error: "border-danger/40",
          success: "border-success/40",
          actionButton:
            "ml-auto shrink-0 whitespace-nowrap rounded-sm bg-accent px-2 py-0.5 text-accent-fg text-xs",
        },
      }}
    />
  );
}
