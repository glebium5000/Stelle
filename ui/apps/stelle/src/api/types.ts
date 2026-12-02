/** Shapes of the data actions' outputs, as the server sends them. See src/stelle/data/models.py. */

export type Column = { name: string; type: string };

export type Rows = {
  columns: Column[];
  rows: unknown[][];
  offset: number;
  truncated: boolean;
  note: string | null;
};

export type TableInfo = { name: string; type: "table" | "view"; row_count: number | null };

export type SourceInfo = {
  name: string;
  kind: string;
  mode: "link" | "import" | null;
  path: string | null;
  sheet: string | null;
  read_only: boolean | null;
  status: "ok" | "unavailable";
  error: string | null;
  skipped_rows: number | null;
  tables: TableInfo[];
};

export type ListSourcesOut = { sources: SourceInfo[]; other_tables: TableInfo[] };

export type ColumnInfo = { name: string; type: string; nullable: boolean };

export type DescribeTableOut = {
  table: string;
  type: "table" | "view";
  columns: ColumnInfo[];
  row_count: number | null;
  sample: Rows;
};

export type QueryOut = {
  status: "done" | "running" | "cancelled";
  job_id: string;
  result_id: string | null;
  total_rows: number | null;
  elapsed_seconds: number;
  page: Rows | null;
  note: string | null;
};

export type JobOut = {
  job_id: string;
  kind: string;
  status: "queued" | "running" | "done" | "failed" | "cancelled";
  elapsed_seconds: number;
  result_id: string | null;
  total_rows: number | null;
  error: { code: string; message: string } | null;
};

export type GetPageOut = { result_id: string; total_rows: number; page: Rows };

export type HistoryStatus = "done" | "failed" | "cancelled" | "refused";

export type HistoryItem = {
  id: number;
  kind: string;
  sql: string;
  actor: string;
  started_at: string;
  duration_ms: number;
  row_count: number | null;
  status: HistoryStatus;
  error_code: string | null;
  result_id: string | null;
};

export type HistoryOut = { total: number; entries: HistoryItem[] };

export type ImportedSource = {
  name: string;
  kind: string;
  mode: "link" | "import";
  row_count: number;
  columns: Column[];
  skipped_rows: number;
};

export type ImportFileOut = { sources: ImportedSource[] };

export type AttachDatabaseOut = {
  name: string;
  kind: string;
  read_only: boolean;
  tables: TableInfo[];
};

export type ExportResultOut = {
  path: string;
  format: "csv" | "parquet" | "xlsx";
  rows: number;
  bytes: number;
  sha256: string;
};

export type DataFile = {
  path: string;
  kind: "csv" | "tsv" | "excel" | "parquet" | "json" | "ndjson" | "sqlite";
  size: number;
  modified: string;
};

export type DataFiles = { files: DataFile[]; truncated: boolean };

export type Approval = {
  id: string;
  action: string;
  action_class: "read" | "write" | "network" | "destructive";
  summary: string;
  actor: string;
  created_at: string;
  status: "pending" | "approved" | "rejected";
};

export type Health = { status: string; version: string; workspace: string };

export type EditorTab = { id: string; title: string; sql: string };
export type EditorTabs = { tabs: EditorTab[]; active: string | null };
