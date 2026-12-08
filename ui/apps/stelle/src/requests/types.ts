/** Shapes of the API client's actions, as the server sends them. See src/stelle/api/. */

export type Row = { name: string; value: string; enabled?: boolean };

export type Part = {
  name: string;
  value?: string;
  file?: string | null;
  filename?: string | null;
  content_type?: string | null;
  enabled?: boolean;
};

export type Body =
  | { type: "none" }
  | { type: "json"; content: string }
  | { type: "form"; fields: Row[] }
  | { type: "multipart"; parts: Part[] }
  | { type: "text"; content: string; content_type: string }
  | { type: "binary"; file: string; content_type: string }
  | { type: "graphql"; query: string; variables: string; operation_name?: string | null };

export type BodyType = Body["type"];

export type Auth =
  | { type: "inherit" }
  | { type: "none" }
  | { type: "bearer"; token: string }
  | { type: "basic"; username: string; password: string }
  | { type: "api_key"; key: string; value: string; add_to: "header" | "query" }
  | { type: "digest"; username: string; password: string }
  | {
      type: "oauth2";
      grant: "client_credentials" | "authorization_code";
      token_url: string;
      authorization_url: string;
      client_id: string;
      client_secret: string;
      scopes: string[];
      audience: string;
      client_auth: "basic" | "body";
    }
  | {
      type: "aws_sigv4";
      access_key: string;
      secret_key: string;
      session_token: string;
      region: string;
      service: string;
    };

export type AuthType = Auth["type"];

export type Settings = {
  timeout_seconds?: number | null;
  follow_redirects?: boolean | null;
  max_redirects?: number | null;
  verify_tls?: boolean | null;
  http2?: boolean | null;
};

/** What a request file says, without its id. */
export type RequestDef = {
  name?: string | null;
  method: string;
  url: string;
  query: Row[];
  headers: Row[];
  body: Body;
  auth: Auth;
  variables: Record<string, string>;
  settings: Settings;
};

export type RequestFile = RequestDef & { id?: string | null };

export type RequestInfo = {
  id: string | null;
  name: string;
  path: string;
  method: string;
  url: string;
  error: string | null;
};

export type FolderInfo = {
  name: string;
  path: string;
  folders: FolderInfo[];
  requests: RequestInfo[];
  error: string | null;
};

export type CollectionInfo = {
  name: string;
  title: string;
  base_url: string;
  environments: string[];
  folders: FolderInfo[];
  requests: RequestInfo[];
  error: string | null;
};

export type ListCollectionsOut = { collections: CollectionInfo[] };

export type LiteralSecret = { field: string; label: string };

export type ReadRequestOut = {
  path: string;
  request: RequestFile;
  written_out: LiteralSecret[];
  uses: string[];
  problem: string | null;
};

export type EnvironmentOut = {
  name: string;
  title: string;
  variables: Record<string, string>;
  error: string | null;
};

export type ListEnvironmentsOut = { collection: string; environments: EnvironmentOut[] };

export type SaveRequestOut = {
  path: string;
  id: string;
  created: boolean;
  changed: boolean;
  diff: string;
  sha256: string | null;
};

export type Header = { name: string; value: string };

export type SentRequest = { method: string; url: string; headers: Header[]; body: string | null };

export type ResponseOut = {
  status: number;
  reason: string;
  http_version: string;
  url: string;
  headers: Header[];
  size_bytes: number;
  content_type: string | null;
  body_text: string | null;
  body_base64: string | null;
  body_path: string | null;
  body_note: string | null;
};

export type Timing = {
  total_ms: number;
  ttfb_ms: number | null;
  download_ms: number | null;
  connect_ms: number | null;
  tls_ms: number | null;
};

export type Hop = {
  status: number;
  method: string;
  url: string;
  location: string;
  elapsed_ms: number;
};

export type ErrorInfo = { code: string; message: string };

export type SendOut = {
  status: "done" | "running" | "cancelled" | "failed";
  send_id: string;
  elapsed_seconds: number;
  request: SentRequest | null;
  response: ResponseOut | null;
  timing: Timing | null;
  redirects: Hop[];
  uses: string[];
  warnings: string[];
  error: ErrorInfo | null;
  note: string | null;
};

export type HistoryItem = {
  id: string;
  started_at: string;
  actor: string;
  outcome: "done" | "failed" | "cancelled";
  method: string;
  url: string;
  status: number | null;
  duration_ms: number | null;
  size_bytes: number | null;
  error_code: string | null;
  collection: string | null;
  request_path: string | null;
  environment: string | null;
};

export type HistoryOut = { total: number; sends: HistoryItem[] };

export type TreeChange = {
  path: string;
  kind: "request" | "folder" | "collection" | "environment";
  files_changed: string[];
  requests_removed: number;
};

export type Cookie = {
  name: string;
  domain: string;
  path: string;
  secure: boolean;
  http_only: boolean;
  expires: string | null;
};

export type CookiesOut = { collection: string; environment: string | null; cookies: Cookie[] };

export type Skipped = { where: string; what: string; reason: string };

export type SecretFound = { name: string; where: string[] };

export type ImportReport = {
  format: string;
  collection: string;
  new_collection: boolean;
  requests: string[];
  folders: string[];
  environments: string[];
  skipped: Skipped[];
  credentials: SecretFound[];
};

export type ExportFormat = "curl" | "curl-ps" | "httpx" | "requests" | "fetch" | "go";

export type ExportOut = {
  path: string;
  format: string;
  code: string;
  uses: { reference: string; env_var: string }[];
  notes: string[];
};

export type TokenStatus = {
  name: string;
  reference: string;
  collection: string | null;
  grant: "client_credentials" | "authorization_code" | null;
  token_set: boolean;
  expires_at: string | null;
  expired: boolean;
  has_refresh: boolean;
  hosts: string[];
  summary: string;
};

export type LoginStarted = { login_id: string; authorization_url: string; expires_in: number };

export type LoginStatus = {
  login_id: string;
  status: "waiting" | "done" | "failed" | "expired";
  token: TokenStatus | null;
  error: string | null;
};
