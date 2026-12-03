# STL-10 — API client engine

Issue: #19

> **API client engine in `src/stelle/api`, plus its actions and `stelle api send`. No import or export, no OAuth or SigV4, no UI: those are STL-11 to STL-13.**

**Model:** Fable 5.2

## 1. Goal

Stelle can keep API requests as plain files and send them: any method, any body, the simple auth types, variables and environments, secrets filled in at send time and only to the hosts they belong to, timing, history and cancel. Everything later in the API client builds on this.

## 2. Context

Read first: `CLAUDE.md`, `docs/brief-api-stage1.md` (all of it; this task is the STL-10 row), `docs/spec-core.md`, `docs/architecture/core.md`, `docs/architecture/security.md`, `docs/decisions.md` (especially STL-09: secret-carrying network calls always ask), and `src/stelle/data/` as the model for how a tool is laid out, registers actions and uses the workspace.

## 3. Scope

**Touch:** `src/stelle/api/`, an `api` extra in `pyproject.toml`, the server import that loads a tool's actions when its extra is installed (follow how `stelle.data` is loaded), `src/stelle/cli/` for `stelle api send`, `tests/api/`, docs in section 6.

### Collection files

- The layout in the brief's Collections section: `collection.yaml`, `environments/*.yaml`, `folder.yaml`, one YAML file per request.
- Pydantic models for each file. Write YAML with a fixed key order, block style and no anchors, so diffs stay small. Use a library that round-trips (for example ruamel.yaml, MIT); check its licence.
- Open and save without edits gives the same bytes. Editing one field changes only its lines. Property-based tests with Hypothesis.
- Request ids are stable and survive renames and moves.

### Variables

- `{{name}}` in the URL, query, headers, body and auth fields. Collection variables, then the active environment, then request variables; later wins.
- Dynamic values `{{$uuid}}`, `{{$timestamp}}`, `{{$isoTimestamp}}`, `{{$randomInt}}`.
- `{{secret:name}}` resolved through the core's `resolve()` at the moment of sending, never earlier, and never written back anywhere.
- An unresolved variable is a `variable_not_found` error before anything is sent, naming the variable and the field.

### Secret host binding

- Each secret the API client uses carries a list of allowed hosts: exact names, or `*.example.com`. Store the list next to the secret's metadata, not in the collection files.
- At send time, after resolving, if a secret's value would go to a host not on its list, refuse with `secret_host_not_allowed` and send nothing. This applies to every actor and isn't affected by session allowances.
- Setting the list is a core function available to `ui` and `cli` only. It isn't an action and never an MCP tool.
- Follow redirects with care: a redirect to another host drops `Authorization` and any header that held a secret, and is checked against the same lists.

### Sending

- httpx, run as a job so it can be cancelled and so the server stays responsive.
- Methods, bodies and settings from the brief's Requests section. Multipart and binary bodies only read files inside the workspace or allowed folders.
- Auth in this task: none, bearer, basic, API key (header or query) and digest, inherited from collection to folder to request.
- Cookie jar per environment, stored under `.stelle/api/`, with clear.
- Timing: total, time to first byte, download. Try httpcore's trace extension for DNS, connect and TLS; keep those only if they're reliable in tests, and record what you found in the decisions log.
- Bodies over 10 MB (setting) stream to `.stelle/cache/api/`; the response keeps the first part and a path to the rest.
- Refuse sends to Stelle's own server port.

### History

Every send stores, under `.stelle/api/history/`: the request as sent with secrets replaced by `secret:name`, status, headers, timing, size, actor, and the body up to a cap. Search by URL, method, status and date.

### Actions

| Action | Class |
| --- | --- |
| `api_list_collections`, `api_read_request`, `api_list_environments` | read |
| `api_history`, `api_get_response` | read |
| `api_send_saved`, `api_send` | network |
| `api_save_request` (create or change one request file; the approval shows a diff) | write |

- A send whose resolved request contains a secret always asks, even with `network` allowed, as decided in STL-09. Check how the dispatcher does this today and reuse it.
- For MCP callers: body capped at 20,000 characters and 200 array items with a note, and `Authorization`, `Cookie`, `Set-Cookie` and `Proxy-Authorization` values redacted.
- Docstrings written for Claude: when to use it, what it returns, whether it asks.

### CLI

`stelle api send <collection>/<path> [--env name] [--json]`, running through the dispatcher as `cli`.

### Test server

`tests/api/server.py`, a FastAPI app started per test session on a free port: echo of method, path, query, headers and body; redirects and a loop; basic, bearer, API key and digest auth; cookies; gzip and brotli; chunked and slow responses; large bodies; images; binary; invalid JSON.

**Don't touch:** `src/stelle/data/`, the UI, the dispatcher, approvals and audit modules except to reuse them, `ci.yml`.

**Dependencies (in the `api` extra):** httpx is already in; a round-tripping YAML library; `h2` for HTTP/2 if you enable it; Hypothesis is already a dev dependency. Check each licence on its own page.

## 4. Acceptance criteria

- Every method, body type and auth type in this task sends correctly to the test server.
- Collections round-trip byte for byte, and editing one header changes one line in one file.
- A secret sent to an allowed host works; to any other host it's refused with nothing sent, from `ui`, `cli` and `mcp`, with and without the `network` allowance, and after a cross-host redirect.
- The secret-leak test covers sends, history, the audit log, approvals, MCP results, errors and logs.
- Cancelling a slow request stops it within a second and records `cancelled` in history.
- From an `mcp:test` actor: reads run; a send without a secret asks unless `network` is allowed; a send with a secret always asks; `api_save_request` asks and its approval shows a diff.
- `stelle api send` works against the test server.
- `uv run poe check` passes and `ci.yml` stays under 5 minutes.

## 5. Tests

Model and file round-trip tests (including property tests), variable resolution, host binding, each auth type, timing, large bodies, cancel, history, dispatcher-level tests for each action from each actor, and the CLI.

## 6. Finish by

Open a PR titled `STL-10: API client engine` starting with `Closes #<this issue>`, and **don't merge it**. Update `docs/roadmap.md` (add an "API client, stage 1" section with STL-10 to STL-14), log decisions in `docs/decisions.md` under STL-10 (YAML library, file format details, how host lists are stored, timing findings), add `docs/architecture/api-engine.md`, update `docs/architecture/security.md` with secret host binding, and save this brief as `docs/handoffs/STL-10.md`. Run humanizer on the new docs.


---
_Generated by [Claude Code](https://claude.ai/code)_
