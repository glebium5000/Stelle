import {
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Field,
  formatBytes,
  formatCount,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  toast,
} from "@stelle/ui";
import { type FormEvent, useEffect, useState } from "react";
import { ApiError, callAction } from "../../api/client";
import type { ExportResultOut } from "../../api/types";

type Format = "csv" | "parquet" | "xlsx";
const EXCEL_MAX_ROWS = 1_048_575;

function defaultPath(title: string, format: Format): string {
  const stem =
    title
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "") || "result";
  const stamp = new Date().toISOString().slice(0, 16).replace(/[-:T]/g, "");
  return `exports/${stem}-${stamp}.${format}`;
}

export function ExportDialog({
  open,
  onOpenChange,
  resultId,
  total,
  title,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  resultId: string;
  total: number;
  title: string;
}) {
  const [format, setFormat] = useState<Format>("csv");
  const [path, setPath] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  // Only when the dialog opens; format changes swap the extension in changeFormat.
  // biome-ignore lint/correctness/useExhaustiveDependencies: see above
  useEffect(() => {
    if (open) {
      setPath(defaultPath(title, format));
      setError(null);
    }
  }, [open]);

  const changeFormat = (next: Format) => {
    setFormat(next);
    setPath((p) => p.replace(/\.(csv|parquet|xlsx)$/i, `.${next}`));
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const out = await callAction<ExportResultOut>("data_export_result", {
        result_id: resultId,
        path: path.trim(),
        format,
      });
      toast.success(`Exported ${formatCount(out.rows)} rows`, {
        description: `${out.path}, ${formatBytes(out.bytes)}`,
      });
      onOpenChange(false);
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError("internal_error", String(e), 0));
    } finally {
      setBusy(false);
    }
  };

  const tooBig = format === "xlsx" && total > EXCEL_MAX_ROWS;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(30rem,calc(100vw-2rem))]">
        <form onSubmit={submit} className="flex min-h-0 flex-col">
          <DialogHeader>
            <DialogTitle>Export result</DialogTitle>
            <DialogDescription>
              Writes all {formatCount(total)} rows to a file in the workspace. Existing files are
              never overwritten.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="flex flex-col gap-3">
            <Field label="Format" htmlFor="export-format">
              <Select value={format} onValueChange={(v) => changeFormat(v as Format)}>
                <SelectTrigger id="export-format">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="csv">CSV</SelectItem>
                  <SelectItem value="parquet">Parquet</SelectItem>
                  <SelectItem value="xlsx">Excel</SelectItem>
                </SelectContent>
              </Select>
            </Field>
            <Field
              label="Path in the workspace"
              htmlFor="export-path"
              error={tooBig ? "Excel holds at most 1,048,575 rows. Pick CSV or Parquet." : null}
            >
              <Input id="export-path" value={path} onChange={(e) => setPath(e.target.value)} />
            </Field>
          </DialogBody>
          <DialogFooter>
            {error ? (
              <p className="mr-auto max-w-[40ch] text-danger text-xs" role="alert">
                {error.message}
              </p>
            ) : null}
            <Button type="submit" variant="primary" disabled={busy || !path.trim() || tooBig}>
              {busy ? "Exporting" : "Export"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
