# STL-03 — Server, CLI and MCP bridge

Issue: #5

> **Server, CLI and MCP plumbing only, with one test action. No data features and no UI screens. Those are STL-04 onwards.**

**Model:** Opus 5.5

## 1. Goal

The three ways into the core work end to end. `stelle serve` runs a local server that only the user's browser and Stelle's own MCP bridge can call. `stelle mcp` connects Claude Code to it. The CLI covers workspace, approvals, audit and secrets. Every call goes through the dispatcher from STL-02.

## 2. Context

Read first: `CLAUDE.md`, `docs/spec-core.md` sections 5 and 7 to 10 and 13, `docs/architecture/core.md`, `docs/decisions.md` (STL-02).

STL-02 review decisions that apply here:

- Plain-text passwords sent by an MCP client stay as STL-02 built them: redacted on disk, held in memory, `approval_expired` after a restart. Keep it.
- The core redacts results, not just what it writes to disk (fix 1 below).

## 3. Scope

**Touch:** `src/stelle/server/`, `src/stelle/cli/`, `src/stelle/mcp/`, small fixes in `src/stelle/core/` listed below, tests, `pyproject.toml`, docs in section 6.

### Fixes to the core from the STL-02 review

1. **Redact results.** `Dispatcher.call` and `ApprovalQueue.approve` return outputs passed through the redactor, for every actor. No secret value leaves the core in a return value. Extend the secret-leak test to cover returned results.
2. **Narrow the secret-key pattern.** `max_tokens`, `token_count`, `tokens_used` and similar counts aren't secrets. Keys whose name is plural `tokens`, or that contain `count`, `limit`, `max` or `min`, don't match. `access_token`, `refresh_token`, `token`, `api_key`, `password` still do. Table-driven test with at least 20 keys either way.
3. **`FileStore` reads `r` and `p` from the file header**, not the class constants, so changing the defaults later doesn't lock users out of old files.

### Server (`stelle serve`)

- FastAPI app factory `create_app(workspace, settings, dispatcher)`, run by uvicorn on 127.0.0.1, port 7240 or the next free one.
- **Two credentials, both random per launch:**
  - **UI token:** put in the URL the browser opens, swapped on first request for an `HttpOnly`, `SameSite=Strict` cookie, then dropped from the URL. Calls with it act as `ui`.
  - **MCP token:** written with the port and PID to `.stelle/server.json` with file mode 0600. Only the MCP bridge reads it. Calls with it act as `mcp:<client>`, where the client name comes from a header the bridge sets.
- **The MCP token can call actions and read approval status. It can't approve, reject, grant allowances or read the audit log.** Those need the UI token. Test every endpoint with both tokens.
- Reject any request whose `Host` isn't `127.0.0.1:<port>` or `localhost:<port>`, and any request with an `Origin` that isn't the server's own. Test a DNS-rebinding `Host` and a cross-site `Origin`.
- Endpoints: `GET /api/health`; `POST /api/actions/{name}` (dispatch); `GET /api/approvals`, `GET /api/approvals/{id}`, `POST /api/approvals/{id}/approve`, `POST /api/approvals/{id}/reject`; `GET|POST|DELETE /api/allowances`; `GET /api/audit` with filters; `GET /api/audit/verify`.
- `StelleError` becomes a JSON error with its `code` and message and a fitting status code. Unexpected errors return `internal_error` with no stack trace in the response.
- Serves the built UI from the package when it exists, and a plain page saying the UI isn't built when it doesn't.
- `server.json` is removed on clean shutdown; a stale one (dead PID) is ignored and replaced.

### MCP bridge (`stelle mcp`)

- Official MCP Python SDK v2 over stdio. Check the current server class and import path in the SDK's README before writing code.
- Finds the server through `.stelle/server.json`. If none is running, starts `stelle serve --no-browser` in the background for that workspace and waits for it to be healthy.
- Forwards each tool call to `POST /api/actions/{name}` with the MCP token. No logic in the bridge.
- Tools for now: `stelle_ping` (read: workspace name, Stelle version, server uptime) and `approval_status` (read: one approval's status and, once decided, its result). Tools are generated from the action registry, with the action's description, input schema and a note on whether it needs approval, so later tasks add tools by registering actions.
- Add a test action `stelle_note` (write: appends a line to `.stelle/notes.txt`) so the approval path can be tried from Claude Code. It stays as a demo.

### CLI

- `stelle init [path]`, `stelle serve [--workspace] [--port] [--no-browser]`, `stelle mcp [--workspace]`.
- `stelle approvals list|show <id>|approve <id>|reject <id>`, `stelle audit show [filters]|verify`, `stelle secrets set|list|delete <name>`.
- `secrets set` reads the value from a hidden prompt or stdin, never from an argument, since arguments end up in shell history and process lists.
- `approvals approve` shows the summary and arguments and asks for confirmation on an interactive terminal. It refuses when stdin isn't a terminal. There's no `--yes`.
- Approval commands talk to the running server when there is one, so held arguments and session allowances apply, and work on the files directly when there isn't.
- `--json` on every command that prints data.
- File secrets backend: the passphrase comes from `STELLE_SECRETS_PASSPHRASE` or a hidden prompt at start.

**Don't touch:** `data`, `api`, `pdf`, the UI app beyond what serving it needs, CI workflows.

**Dependencies:** `fastapi`, `uvicorn`, `mcp` (2.x), `httpx`. Check each licence on its own page.

## 4. Acceptance criteria

- `stelle init demo && stelle serve --workspace demo` opens the browser to the placeholder page, authenticated by cookie, with the token gone from the address bar.
- `claude mcp add stelle -- stelle mcp --workspace <path>` registers the bridge. In Claude Code, `stelle_ping` answers; `stelle_note` returns pending; `stelle approvals approve <id>` in a terminal writes the note; `approval_status` then shows the result.
- The MCP token gets 403 on approve, reject, allowances and audit. The UI token works on all of them.
- Wrong `Host` or foreign `Origin` gets 403. No token gets 401.
- The secret-leak test passes, now including returned results, HTTP responses and CLI output.
- `stelle approvals approve` with stdin piped is refused.
- `uv run poe check` passes.

## 5. Tests

Server tests with FastAPI's test client, bridge tests with the MCP SDK's own client over stdio against a real `stelle serve` subprocess, CLI tests with Typer's runner, plus the core fixes above.

## 6. Finish by

Open a PR titled `STL-03: server, CLI and MCP bridge` starting with `Closes #<this issue>`, and **don't merge it**. Update `docs/roadmap.md`, log decisions in `docs/decisions.md` under STL-03, save this brief as `docs/handoffs/STL-03.md`, and add `docs/architecture/security.md`. That page must say plainly what approvals protect against and what they don't: they stop an agent that only has Stelle's MCP tools; an agent that can also run shell commands as the user can do anything the user can, including reading `.stelle/` files. Add a "Use with Claude Code" section to the README. Run humanizer on the new docs.
