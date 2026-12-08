/** Calls to Stelle's local server. The browser sends the UI cookie on every request. */

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;

  constructor(code: string, message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
  }
}

type Envelope = { code?: unknown; message?: unknown };

async function errorFrom(response: Response): Promise<ApiError> {
  try {
    const body = (await response.json()) as Envelope;
    if (typeof body.code === "string" && typeof body.message === "string") {
      return new ApiError(body.code, body.message, response.status);
    }
  } catch {
    // Not JSON. Fall through.
  }
  return new ApiError(
    "http_error",
    `The server answered ${response.status}. Check that Stelle is still running.`,
    response.status,
  );
}

async function send(path: string, init: RequestInit = {}): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path, { credentials: "same-origin", ...init });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(
      "server_unreachable",
      "Can't reach Stelle's server. Check it's running, then reload the page.",
      0,
    );
  }
  if (!response.ok) throw await errorFrom(response);
  return response;
}

export async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await send(path, { signal });
  return (await response.json()) as T;
}

export async function sendJson<T>(
  method: "POST" | "PUT",
  path: string,
  body?: unknown,
): Promise<T> {
  const response = await send(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return (await response.json()) as T;
}

export async function deleteJson<T>(path: string): Promise<T> {
  const response = await send(path, { method: "DELETE" });
  return (await response.json()) as T;
}

type ActionResult<T> =
  | { status: "ok"; action: string; output: T }
  | { status: "pending"; approval_id: string; summary: string };

/** Run a core action as the UI. UI calls never wait for approval, so a pending result is a bug. */
export async function callAction<T>(name: string, args: object = {}): Promise<T> {
  const result = await sendJson<ActionResult<T>>("POST", `/api/actions/${name}`, args);
  if (result.status !== "ok") {
    throw new ApiError(
      "approval_required",
      `${name} is waiting for approval ${result.approval_id}. Approve it, then try again.`,
      202,
    );
  }
  return result.output;
}

/** Raw bytes, for Arrow pages. Returns the body and the response headers. */
export async function getBytes(
  path: string,
  signal?: AbortSignal,
): Promise<{ bytes: Uint8Array; headers: Headers }> {
  const response = await send(path, { signal });
  return { bytes: new Uint8Array(await response.arrayBuffer()), headers: response.headers };
}

/** Send a file as the request body, as it is. */
export async function putFile<T>(path: string, file: Blob): Promise<T> {
  const response = await send(path, {
    method: "PUT",
    headers: { "Content-Type": "application/octet-stream" },
    body: file,
  });
  return (await response.json()) as T;
}
