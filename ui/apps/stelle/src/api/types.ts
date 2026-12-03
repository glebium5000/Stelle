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
  /** The background profile started after the import. */
  profile_job_id?: string | null;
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

export type ActionClass = "read" | "write" | "network" | "destructive";

export type ErrorInfo = { code: string; message: string };

export type Approval = {
  id: string;
  action: string;
  action_class: ActionClass;
  /** As stored on disk, with secrets redacted. */
  args: Record<string, unknown>;
  summary: string;
  actor: string;
  created_at: string;
  status: "pending" | "approved" | "rejected";
  decided_by: string | null;
  decided_at: string | null;
  result: Record<string, unknown> | null;
  error: ErrorInfo | null;
  args_held_in_memory: boolean;
};

export type Allowances = { allowed: ActionClass[] };

export type AuditEntry = {
  ts: string;
  actor: string;
  tool: string;
  args: Record<string, unknown>;
  action_class: ActionClass | null;
  approval: "not_required" | Record<string, unknown>;
  result: Record<string, unknown>;
  hashes: Record<string, string>;
  prev_hash: string;
  hash: string;
};

export type AuditPage = {
  total: number;
  offset: number;
  entries: AuditEntry[];
  tools: string[];
  actors: string[];
};

export type VerifyResult = {
  ok: boolean;
  entries: number;
  line: number | null;
  reason: string | null;
};

export type Health = { status: string; version: string; workspace: string };

export type EditorTab = { id: string; title: string; sql: string };
export type EditorTabs = { tabs: EditorTab[]; active: string | null };

// Schema, profiles, explain and formatting

export type SchemaTable = {
  name: string;
  type: "table" | "view";
  row_count: number | null;
  columns: Column[] | null;
};

export type SchemaSource = {
  name: string;
  kind: string;
  mode?: "link" | "import" | null;
  status: "ok" | "unavailable";
  error: string | null;
  tables: SchemaTable[];
};

export type SchemaOut = {
  sources: SchemaSource[];
  other_tables: SchemaTable[];
  truncated: boolean;
  note: string | null;
};

export type ValueCount = { value: unknown; count: number };
export type HistogramBin = { start: number | string; end: number | string; count: number };
export type ProfileFlagCode =
  | "mostly_null"
  | "single_value"
  | "numbers_as_text"
  | "dates_as_text"
  | "outliers"
  | "looks_like_id";

export type ColumnProfile = {
  name: string;
  type: string;
  category: "number" | "date" | "text" | "boolean" | "other";
  null_count: number;
  null_rate: number;
  distinct_count: number | null;
  distinct_approximate: boolean;
  min: unknown;
  max: unknown;
  mean: number | null;
  std: number | null;
  quartiles: unknown[] | null;
  top_values: ValueCount[];
  histogram: HistogramBin[] | null;
  outliers: number | null;
  flags: { code: ProfileFlagCode; reason: string }[];
};

export type TableProfile = {
  table: string;
  row_count: number;
  profiled_rows: number;
  sampled: boolean;
  fingerprint: string;
  created_at: string;
  elapsed_seconds: number;
  columns: ColumnProfile[];
};

export type ProfileOut = {
  status: "done" | "running" | "cancelled";
  job_id: string | null;
  from_cache: boolean;
  profile: TableProfile | null;
  note: string | null;
};

export type FormatSqlOut = { sql: string; changed: boolean; note: string | null };

/** One part of a statement. `sql.slice(start, end)` is `text`, counting Unicode code points. */
export type ExplainItem = { start: number; end: number; text: string; sentence: string };

export type TableRead = ExplainItem & {
  name: string;
  alias: string | null;
  qualified: string | null;
  source: string | null;
  source_kind: string | null;
  columns: string[];
};

export type ColumnRead = ExplainItem & {
  table: string;
  column: string;
  references: { start: number; end: number }[];
};

export type JoinItem = ExplainItem & {
  join_type: string;
  left: string[];
  right: string;
  condition: string | null;
  using: string[];
  keys: { left: string; right: string }[];
};

export type FilterItem = ExplainItem & { clause: "where" | "having" | "qualify" };
export type GroupItem = ExplainItem & { columns: string[] };
export type AggregateItem = ExplainItem & {
  function: string;
  distinct: boolean;
  arguments: string[];
};
export type WindowItem = ExplainItem & {
  function: string;
  partition_by: string[];
  order_by: string[];
  frame: string | null;
};
export type OrderItem = ExplainItem & { expression: string; descending: boolean };
export type LimitItem = ExplainItem & { value: string };
export type SetOperationItem = ExplainItem & { operator: string; by_name: boolean };
export type OutputItem = ExplainItem & { name: string; expression: string; sources: string[] };
export type SubqueryItem = ExplainItem & {
  location: string;
  kind: "scalar" | "exists" | "in" | "table" | "other";
  correlated: boolean;
  query: QueryExplain;
};
export type CTEItem = ExplainItem & { name: string; recursive: boolean; query: QueryExplain };

export type QueryExplain = {
  kind: string;
  start: number;
  end: number;
  sentence: string;
  distinct: boolean;
  ctes: CTEItem[];
  tables: TableRead[];
  columns: ColumnRead[];
  joins: JoinItem[];
  filters: FilterItem[];
  group_by: GroupItem[];
  aggregates: AggregateItem[];
  windows: WindowItem[];
  order_by: OrderItem[];
  limit: LimitItem | null;
  offset: LimitItem | null;
  set_operations: SetOperationItem[];
  branches: QueryExplain[];
  subqueries: SubqueryItem[];
  outputs: OutputItem[];
};

export type StatementExplain = {
  type: string;
  start: number;
  end: number;
  sentence: string;
  target: string | null;
  query: QueryExplain | null;
};

export type ExplainProblem = {
  message: string;
  start: number | null;
  end: number | null;
  line: number | null;
  column: number | null;
};

export type ExplainOut = {
  ok: boolean;
  statement: StatementExplain | null;
  error: ExplainProblem | null;
  warnings: ExplainProblem[];
  note?: string | null;
};

// Notebooks. See src/stelle/data/notebooks/models.py.

export type NotebookInfo = {
  name: string;
  path: string;
  modified_at: string;
  size_bytes: number;
  cells: number;
  unsaved: boolean;
};

export type ListNotebooksOut = { notebooks: NotebookInfo[] };

export type CellKind = "prose" | "sql" | "python" | "vega-lite";
export type CellState = "fresh" | "stale" | "running" | "error";
export type CellRef = { key: string; label: string };

export type CellOutput = {
  key: string;
  status: "ok" | "error";
  stale: boolean;
  row_count: number | null;
  columns: Column[] | null;
  text: string | null;
  text_truncated: boolean;
  error: ErrorInfo | null;
  elapsed_seconds: number;
  finished_at: string;
};

export type NotebookCell = {
  key: string;
  kind: CellKind;
  id: string | null;
  data: string | null;
  source: string;
  state: CellState | null;
  queued: boolean;
  error: ErrorInfo | null;
  note: string | null;
  reads: CellRef[];
  read_by: CellRef[];
  output: CellOutput | null;
};

export type NotebookView = {
  name: string;
  path: string;
  version: number;
  unsaved: boolean;
  conflict: boolean;
  sql_schema: string;
  kernel: "not_started" | "idle" | "busy";
  running: boolean;
  cells: NotebookCell[];
  note: string | null;
  /** Unsaved edits from before the server restarted, waiting for restore or discard. */
  draft?: { written_at: string; file_changed: boolean } | null;
};

export type EditOp =
  | { op: "set_source"; cell: string; source: string }
  | { op: "set_id"; cell: string; id: string | null }
  | { op: "set_data"; cell: string; data: string | null }
  | {
      op: "insert";
      after: string | null;
      kind: CellKind;
      source?: string;
      id?: string | null;
      data?: string | null;
    }
  | { op: "delete"; cell: string };

export type EditNotebookOut = { notebook: NotebookView; created: string[] };

export type RunCellOut = {
  status: "done" | "running" | "cancelled";
  notebook: string;
  run_id: string;
  ran: string[];
  cells: NotebookCell[];
  note: string | null;
};

export type ProposalDiff = {
  notebook: string;
  path: string;
  change: "added" | "changed" | "unchanged";
  creates_notebook: boolean;
  diff: string;
  error: ErrorInfo | null;
};

// Chart templates. See src/stelle/data/charts/models.py.

export type SlotKind = "temporal" | "quantitative" | "nominal" | "ordinal" | "id";
export type TemplateGroup = "fraud" | "product" | "finance" | "general";
export type TemplateOrigin = "builtin" | "workspace" | "user";
export type OptionValue = number | string;

export type TemplateSlot = {
  name: string;
  kind: SlotKind;
  required: boolean;
  label: string | null;
  hint: string | null;
  with_time: boolean;
};

export type TemplateOption = {
  name: string;
  label: string | null;
  type: "integer" | "number" | "choice";
  default: OptionValue;
  min: number | null;
  max: number | null;
  choices: string[];
};

export type TemplateInfo = {
  id: string;
  name: string;
  group: TemplateGroup;
  group_label: string;
  question: string;
  origin: TemplateOrigin;
  slots: TemplateSlot[];
  options: TemplateOption[];
  /** True when applying it adds a SQL cell that aggregates before the chart. */
  has_prep: boolean;
  notes: string | null;
};

export type SlotGuess = {
  slot: string;
  column: string | null;
  reason: string;
  /** Every column whose type the slot takes, best first. */
  candidates: string[];
};

export type TemplateMatch = {
  template: TemplateInfo;
  fits: boolean;
  score: number;
  guesses: SlotGuess[];
  missing: string[];
  blocked: string | null;
};

export type TemplateProblem = { path: string; message: string };

export type ListChartTemplatesOut = {
  templates: TemplateInfo[];
  matches: TemplateMatch[];
  columns: Column[] | null;
  problems: TemplateProblem[];
  note: string | null;
};

export type SlotMapping = Record<string, string | null>;
export type OptionValues = Record<string, OptionValue>;

export type NewCell = {
  id: string;
  language: "sql" | "vega-lite";
  source: string;
  data: string | null;
};

export type RenderedTemplate = {
  template: string;
  mapping: SlotMapping;
  options: OptionValues;
  /** The prep SQL cell, when the template has one, then the chart. */
  cells: NewCell[];
};

export type ChartPreview = {
  rendered: RenderedTemplate;
  spec: Record<string, unknown>;
  rows: Record<string, unknown>[];
  sampled_rows: number;
  total_rows: number;
  error: ErrorInfo | null;
};

export type ApplyDiff = {
  notebook: string;
  path: string;
  cells: NewCell[];
  diff: string;
  error: ErrorInfo | null;
};

export type SlotPick = {
  column: string;
  slot?: string | null;
  kind?: SlotKind | null;
  required?: boolean;
  hint?: string | null;
};

export type SaveScope = "workspace" | "user";

export type SaveTemplateArgs = {
  notebook: string;
  cell: string;
  name: string;
  group?: TemplateGroup;
  question?: string | null;
  slots?: SlotPick[];
  replace?: boolean;
  scope?: SaveScope;
};

export type SaveDraft = {
  id: string;
  path: string;
  yaml: string;
  replaces: boolean;
  slots: SlotPick[];
  columns: Column[];
  error: ErrorInfo | null;
};

export type SavedTemplate = {
  id: string;
  name: string;
  origin: TemplateOrigin;
  path: string;
  replaced: boolean;
  template: TemplateInfo;
  yaml: string;
  sha256: string;
};
