import type {
  Auth,
  AuthType,
  Body,
  BodyType,
  LiteralSecret,
  RequestDef,
  RequestFile,
  Row,
} from "./types";

export const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"] as const;

export function emptyRequest(): RequestDef {
  return {
    method: "GET",
    url: "",
    query: [],
    headers: [],
    body: { type: "none" },
    auth: { type: "inherit" },
    variables: {},
    settings: {},
  };
}

/** A request with every field present, from a file that leaves defaults out. */
export function normalise(file: RequestFile | RequestDef): RequestDef {
  const base = emptyRequest();
  const def: RequestDef = {
    name: file.name ?? null,
    method: file.method ?? base.method,
    url: file.url ?? base.url,
    query: file.query ?? base.query,
    headers: file.headers ?? base.headers,
    body: file.body ?? base.body,
    auth: file.auth ?? base.auth,
    variables: file.variables ?? base.variables,
    settings: file.settings ?? base.settings,
  };
  return def;
}

function stable(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(stable);
  if (value && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const key of Object.keys(value).sort()) {
      const v = (value as Record<string, unknown>)[key];
      if (v !== undefined) out[key] = stable(v);
    }
    return out;
  }
  return value;
}

/** Rows with `enabled: true` and without it say the same. */
function tidyRows(rows: Row[]): Row[] {
  return rows.map(({ enabled, ...rest }) => (enabled === false ? { ...rest, enabled } : rest));
}

function comparable(def: RequestDef): unknown {
  const body =
    def.body.type === "form" ? { ...def.body, fields: tidyRows(def.body.fields) } : def.body;
  return stable({
    ...def,
    name: def.name || null,
    query: tidyRows(def.query),
    headers: tidyRows(def.headers),
    body,
  });
}

export function sameRequest(a: RequestDef, b: RequestDef): boolean {
  return JSON.stringify(comparable(a)) === JSON.stringify(comparable(b));
}

/** A new body of `type`, keeping text the old one had where the new one can hold it. */
export function switchBody(old: Body, type: BodyType): Body {
  if (old.type === type) return old;
  const text = "content" in old ? old.content : "";
  switch (type) {
    case "none":
      return { type: "none" };
    case "json":
      return { type: "json", content: text };
    case "text":
      return { type: "text", content: text, content_type: "text/plain" };
    case "form":
      return {
        type: "form",
        fields:
          old.type === "multipart"
            ? old.parts.map((p) => ({ name: p.name, value: p.value ?? "" }))
            : [],
      };
    case "multipart":
      return {
        type: "multipart",
        parts: old.type === "form" ? old.fields.map((f) => ({ ...f })) : [],
      };
    case "binary":
      return { type: "binary", file: "", content_type: "application/octet-stream" };
    case "graphql":
      return { type: "graphql", query: "", variables: "" };
  }
}

/** A new auth of `type`, keeping a username or token the old one had. */
export function switchAuth(old: Auth, type: AuthType): Auth {
  if (old.type === type) return old;
  const username = "username" in old ? old.username : "";
  const password = "password" in old ? old.password : "";
  switch (type) {
    case "inherit":
    case "none":
      return { type };
    case "bearer":
      return { type: "bearer", token: old.type === "api_key" ? old.value : "" };
    case "basic":
      return { type: "basic", username, password };
    case "digest":
      return { type: "digest", username, password };
    case "api_key":
      return {
        type: "api_key",
        key: "X-API-Key",
        value: old.type === "bearer" ? old.token : "",
        add_to: "header",
      };
    case "oauth2":
      return {
        type: "oauth2",
        grant: "client_credentials",
        token_url: "",
        authorization_url: "",
        client_id: "",
        client_secret: "",
        scopes: [],
        audience: "",
        client_auth: "basic",
      };
    case "aws_sigv4":
      return {
        type: "aws_sigv4",
        access_key: "",
        secret_key: "",
        session_token: "",
        region: "",
        service: "",
      };
  }
}

export const BODY_LABELS: Record<BodyType, string> = {
  none: "None",
  json: "JSON",
  form: "Form URL-encoded",
  multipart: "Multipart",
  text: "Raw text",
  binary: "Binary file",
  graphql: "GraphQL",
};

export const AUTH_LABELS: Record<AuthType, string> = {
  inherit: "Inherit from folder",
  none: "None",
  bearer: "Bearer token",
  basic: "Basic",
  api_key: "API key",
  digest: "Digest",
  oauth2: "OAuth 2.0",
  aws_sigv4: "AWS Signature v4",
};

/**
 * Which written-out credentials to mask, as the fields the server named. A row field
 * (`headers[2]`) masks that row's value while it still holds what the file had.
 */
export function maskedFields(
  written: readonly LiteralSecret[],
  draft: RequestDef,
  saved: RequestDef | null,
): Set<string> {
  const out = new Set<string>();
  for (const item of written) {
    const row = /^(headers|query|body\.fields|body\.parts)\[(\d+)\]$/.exec(item.field);
    if (row && saved) {
      const index = Number(row[2]);
      const pick = (d: RequestDef): string | undefined => {
        const list =
          row[1] === "headers"
            ? d.headers
            : row[1] === "query"
              ? d.query
              : d.body.type === "form"
                ? d.body.fields
                : d.body.type === "multipart"
                  ? d.body.parts
                  : [];
        return list[index]?.value;
      };
      if (pick(draft) !== undefined && pick(draft) === pick(saved)) out.add(item.field);
    } else {
      out.add(item.field);
    }
  }
  return out;
}

/** The method's colour class, for the small label in the tree and tabs. */
export function methodTone(method: string): string {
  switch (method.toUpperCase()) {
    case "GET":
      return "text-success";
    case "POST":
      return "text-accent";
    case "PUT":
    case "PATCH":
      return "text-warning";
    case "DELETE":
      return "text-danger";
    default:
      return "text-muted";
  }
}
