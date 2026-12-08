import {
  Button,
  Code,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  toast,
} from "@stelle/ui";
import { ApiError, callAction } from "../../api/client";
import type { ExportFormat, ExportOut } from "../../requests/types";

const FORMATS: [ExportFormat, string][] = [
  ["curl", "curl (bash)"],
  ["curl-ps", "curl (PowerShell)"],
  ["httpx", "Python httpx"],
  ["requests", "Python requests"],
  ["fetch", "JavaScript fetch"],
  ["go", "Go net/http"],
];

/** Copy a saved request as code. Secrets come out as environment variables, never values. */
export function CopyAsMenu({
  path,
  environment,
  disabled,
}: {
  path: string | null;
  environment: string | null;
  disabled: boolean;
}) {
  const copy = async (format: ExportFormat, label: string) => {
    if (!path) return;
    try {
      const out = await callAction<ExportOut>("api_export_code", {
        request: path,
        format,
        environment,
      });
      await navigator.clipboard.writeText(out.code);
      const vars = out.uses.map((u) => u.env_var).join(", ");
      toast.success(`Copied as ${label}`, {
        description: vars ? `Set ${vars} before you run it.` : out.notes.join(" ") || undefined,
      });
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : String(e));
    }
  };

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          disabled={disabled || !path}
          title={path ? undefined : "Save the request first"}
        >
          <Code aria-hidden />
          Copy as
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {FORMATS.map(([format, label]) => (
          <DropdownMenuItem key={format} onSelect={() => void copy(format, label)}>
            {label}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
