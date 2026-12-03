# API client, stage 1 brief

Stage 1 delivers an API client you can use instead of Postman for everyday work. You can build and send requests with any method, body and auth type, keep them in collections as plain files, switch environments, read responses properly, and import what you already have. Claude can read your collections and send requests through MCP. Requests that carry a secret, or that Claude sends, wait for your approval.

It builds on the shared core and the conventions of the data workbench: actions through the dispatcher, approvals, the audit log, the secret store and the design system.

## What makes it different

- **Collections are plain files.** One YAML file per request, readable in a pull request.
- **An agent can drive it safely.** Secrets are filled in by the server at send time, so the model never sees them. Any request that carries a secret asks first.
- **Secrets are bound to hosts.** A secret can only be sent to the hosts you listed for it. This stops a prompt-injected agent from mailing your Stripe key to another server, even with network calls allowed.
- **Every send is logged.** The audit log keeps the method, the URL with secrets replaced, the status and the timing. It never keeps bodies.

## Scope

### Requests

- Methods: GET, POST, PUT, PATCH, DELETE, HEAD, OPTIONS, plus custom.
- URL with path and query parameters; a query table that stays in sync with the URL.
- Headers table with enable and disable per row.
- Bodies: none, JSON, form URL-encoded, multipart with files (paths inside the workspace), raw text with a content type, binary from a file, and GraphQL (query and variables, sent as JSON). GraphQL introspection is stage 2.
- Settings per request with collection defaults: timeout, follow redirects (with a maximum), TLS verification (a warning when off), HTTP/2.
- Cookies: a cookie jar per environment, viewable and clearable.

### Auth

In this order: none, bearer token, basic, API key (header or query), OAuth 2.0 client credentials, OAuth 2.0 authorisation code with PKCE, digest, AWS Signature Version 4.

- Auth is set on the collection, a folder or the request; a request inherits by default.
- OAuth 2.0 via Authlib. The PKCE redirect lands on a route of the local Stelle server. Tokens are stored in the secret store, refreshed when they expire, and shown only as "token set, expires at ...".
- SigV4 via botocore's signer or requests-aws4auth; check size and licence, and pick one. Test against AWS's published signing test vectors.

### Variables and environments

- `{{name}}` anywhere in the URL, headers, body and auth. Resolution order, later wins: collection variables, the active environment, request variables.
- Secrets as `{{secret:name}}`. They're resolved only when the request is sent and only in the core.
- **Host binding:** each secret used by the API client has a list of allowed hosts (exact host, or a leading `*.` wildcard). Sending a resolved secret to any other host is refused with `secret_host_not_allowed`, whoever asks. Setting the list is a UI or CLI action, never an MCP one.
- Dynamic values: `{{$uuid}}`, `{{$timestamp}}`, `{{$isoTimestamp}}`, `{{$randomInt}}`.
- An unresolved variable is an error before sending, naming the variable and where it was used.

### Collections

```
collections/
  stripe/
    collection.yaml        # name, base URL, default auth, variables, settings
    environments/
      test.yaml
      live.yaml
    customers/
      folder.yaml          # optional: auth and variables for the folder
      list-customers.yaml
      create-customer.yaml
```

- One YAML file per request, with a stable key order and block style, so a diff shows only what changed. Request ids are stable and survive renames.
- Round trip: open and save without edits gives the same bytes.
- Ordering inside a folder is a field in `folder.yaml`, so reordering touches one file.

### Import and export

- **Import:** Postman collection v2.1 (with environments), Bruno `.bru` collections, Insomnia v4 and v5 exports, OpenAPI 3.0 and 3.1 (one request per operation, examples as bodies, servers as an environment), and curl commands. Postman's JavaScript scripts are not converted: each import report lists what was skipped and why.
- **Export:** a request as curl (bash and PowerShell quoting), and as code for Python httpx, Python requests, JavaScript fetch and Go net/http. Write the generators yourself; the obvious library has a licence conflict between its repo and its package.
- Secrets never appear in an export; they stay as `{{secret:name}}`.

### Sending and responses

- httpx as the engine, sync inside a job so a send can be cancelled.
- Timing: total, time to first byte and download time. Use httpcore's trace extension to also get DNS, connect and TLS if it works reliably; if not, say so and leave them out.
- Response view: status, size, timing bar, headers, cookies set, and the body as pretty JSON with a collapsible tree and search, raw text, an image preview, HTML as source (never rendered or run), and hex for binary.
- Bodies over a limit (default 10 MB) stream to `.stelle/cache/api/` and the view shows the first part with an option to save the whole thing.
- A JSONPath filter on JSON bodies.

### History

- Every send: request as sent (secrets replaced by `secret:name`), status, timing, size, actor, and the response body up to a cap, under `.stelle/api/history/`. Searchable by URL, method, status and date.
- Open a history entry as a new request, or compare two responses (stage 2 adds a proper diff; stage 1 shows them side by side).

### MCP tools

| Action | Does | Class |
| --- | --- | --- |
| `api_list_collections` | Collections, folders and requests with ids | read |
| `api_read_request` | One request's definition, with secrets as references | read |
| `api_list_environments` | Environments and their variable names (values of secret variables never shown) | read |
| `api_history` | Recent sends, filterable | read |
| `api_get_response` | A stored response by history id, capped | read |
| `api_export_code` | A request as curl or code | read |
| `api_send_saved` | Send a saved request with an environment | network |
| `api_send` | Send an ad hoc request | network |
| `api_save_request` | Create or change a request file; the approval shows a diff | write |
| `api_import` | Import a file into a collection | write |

- Any send whose resolved request contains a secret always asks, even with network allowed. This follows the STL-09 decision.
- Responses to MCP callers are capped (20,000 characters of body, first 200 array items) with a note on how to read more. `Authorization`, `Cookie`, `Set-Cookie` and `Proxy-Authorization` values are always redacted for MCP callers.
- `api_send` and `api_send_saved` refuse to call Stelle's own server port.

### UI

- **API** section in the left navigation.
- Collections tree with folders, drag to reorder, and right-click actions (new, duplicate, rename, delete with confirmation).
- Request editor in tabs: method and URL bar, then Params, Headers, Body, Auth, Variables and Settings tabs; Ctrl/Cmd+Enter to send.
- Environment picker in the top bar, with an editor for environments and secret fields that save to the secret store with their allowed hosts.
- Response pane beside or below the editor, switchable.
- History panel, import dialog with the import report, and "Copy as" for curl and code.
- Built only from `ui/packages/ui`; follows `docs/design.md`.

### CLI

- `stelle api send <collection>/<path> [--env name] [--json]`
- `stelle api import <file> [--into collection]`
- `stelle api export <collection>/<path> --as curl|python|js|go`

## Test setup

- A local test server in `tests/api/server.py` (FastAPI) covering echo of everything received, redirects and redirect loops, every auth type, cookies, gzip and brotli, chunked and slow responses, large bodies, images, binary and invalid JSON.
- A fake OAuth 2.0 provider for client credentials, PKCE, refresh and expiry.
- AWS's SigV4 test suite vectors.
- Import fixtures: one real-world-shaped export from each supported tool (hand-written, no third-party data), plus broken ones.

## Done when

- Every method, body type and auth type sends correctly to the test server, with tests.
- A collection round-trips byte for byte, and editing one header changes one line in one file.
- Each import format brings in a sample with the expected requests, folders and variables, and its report lists what was skipped.
- The curl export of every test request, run with real curl, gets the same response from the test server as the original.
- A secret used in a request never appears in the UI after saving, in history, the audit log, exports, MCP results, approvals or logs. The leak test covers all of them.
- Sending a secret to a host outside its list is refused, from every actor, including after the `network` allowance is granted.
- From Claude Code: list collections, read a request, send a saved request without a secret (with network allowed it runs; without, it asks), send one with a secret (always asks), and propose a new request (diff in Approvals).
- The PKCE flow completes against the fake provider in the browser, in the E2E workflow.
- Screenshots of the API view in light and dark, and a short demo clip added to the release material.
- CI stays under 5 minutes. Tagged release `v0.2.0`.

## Out of scope for stage 1

Pre-request and post-response scripts, assertions, the collection runner, data-driven runs, GraphQL introspection, WebSocket, server-sent events, gRPC, client certificates, proxies, the OpenAPI editor, contract tests, mock server, monitors, generated docs, response diff, AI-generated tests. Those are stages 2 and 3.

## Session plan

| ID | Session | End state | Model |
| --- | --- | --- | --- |
| STL-10 | Engine | Collection file format with round trip, variables and environments, secret host binding, sending with httpx (all methods and bodies, none/bearer/basic/API key/digest auth), timing, history, cancel; actions and CLI `send`; test server | Fable 5.2 |
| STL-11 | Import and export | Postman, Bruno, Insomnia, OpenAPI and curl import with reports; curl and code export; `stelle api import/export` | Opus 5.5 |
| STL-12 | OAuth, SigV4 and MCP | OAuth 2.0 client credentials and PKCE with token storage and refresh, SigV4, the full MCP tool set with caps and redaction, the secret-host refusal tests from every actor | Opus 5.5 |
| STL-13 | UI | API view: tree, editor tabs, environments, response viewer, history, import dialog, copy as code; Playwright including PKCE | Opus 5.5 |
| STL-14 | Hardening and v0.2.0 | Leak test across everything, security review of the new attack surface (SSRF from MCP, header injection, response rendering), checklist, docs, demo clip, release | Opus 5.5 |

STL-11 and STL-12 run in parallel after STL-10. STL-13 can start after STL-10, using the engine's actions, and picks up STL-11 and STL-12's actions as they merge.
