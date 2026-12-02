import { cn } from "@stelle/ui";

/** A value as indented JSON, for arguments and results. Long ones scroll. */
export function JsonBlock({
  value,
  label,
  className,
}: {
  value: unknown;
  label: string;
  className?: string;
}) {
  return (
    <figure aria-label={label} className={cn("m-0", className)}>
      <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-sm border border-line bg-surface px-2 py-1.5 font-mono text-xs">
        {JSON.stringify(value, null, 2)}
      </pre>
    </figure>
  );
}

/** A timestamp as `2 Dec 2026, 14:03:11` in the browser's time zone. */
export function formatTime(iso: string): string {
  return new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}
