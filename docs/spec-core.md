# Stelle core spec

Stelle is a set of three local tools: a data workbench, an API client and a PDF toolkit. They share one core, one server and one web app. This document defines that core. Each tool has its own brief.

Status: agreed 2 Dec 2026. Change it by editing this file in a pull request, not by drifting from it in code.

## 1. Principles

1. **Local-first, single user.** Everything runs on the user's machine and binds to 127.0.0.1. The same build can later run on a Linux server with login switched on, so nothing may assume a desktop session except the keychain backend.
2. **One function, three ways in.** Every capability is a Python function in the core. The HTTP API, the CLI and the MCP server are thin layers over it. No logic lives in a layer.
3. **Claude proposes, the user approves.** Reading is free. Anything that changes data, sends a network request or writes a file goes through the approval queue unless the user has allowed that class of action for the session.
4. **Every AI action is logged.** The audit log records what was called, with what, what came back and who approved it. Secrets never appear in it.
5. **Plain files.** Notebooks, collections, recipes, settings and the audit log are text files a user can read, diff and keep in git.
6. **Permissive licences only.** MIT, BSD, Apache-2.0, ISC or MPL-2.0. CI fails on anything else (section 12).

## 2. Repository layout

One public monorepo, MIT licence.

```
stelle/
  pyproject.toml            # one Python package: stelle, with extras [data] [api] [pdf]
  src/stelle/
    core/                   # shared: workspace, config, secrets, audit, approvals, errors
    data/                   # data workbench
    api/                    # API client
    pdf/                    # PDF toolkit
    server/                 # FastAPI app factory, routers, static UI, local auth
    cli/                    # Typer app: stelle <tool> <command>
    mcp/                    # MCP server, tool registry
  ui/                       # React app (pnpm workspace)
    packages/ui/            # shared design system
    apps/stelle/            # the web app: /data, /api, /pdf
  tests/                    # pytest: unit, integration, fixtures
  docs/                     # voice.md, this spec, briefs, architecture notes
  scripts/                  # fixture generators, release helpers
  .github/workflows/        # CI
  CLAUDE.md
```

Install: `uv tool install "stelle[data]"`. Start: `stelle serve`, which starts the server and opens the browser. Each tool's heavy dependencies sit in its extra, so installing the data workbench does not pull in OpenCV.

Python 3.12 or later. Use current stable versions of every dependency at build time and confirm APIs with Context7, since MCP SDK v2, DuckDB 2.0 and Tailwind 4 all changed recently.

## 3. Workspace

A workspace is a folder the user opens. It holds everything for one piece of work.

```
my-analysis/
  stelle.toml               # workspace settings
  sources.yaml              # data sources (files, databases), secret references only
  notebooks/                # data workbench notebooks (.md)
  collections/              # API client collections
  recipes/                  # PDF batch recipes
  .stelle/                  # machine state, gitignored by default
    workspace.duckdb
    cache/
    audit/audit.jsonl
    approvals/
```

`stelle init` creates the folder and a `.gitignore`. The core exposes a `Workspace` object that every tool receives; no tool reads paths on its own.

## 4. Errors and results

- All public core functions take and return Pydantic models. These models are the single definition used by the HTTP API, the CLI output and the MCP tool schemas.
- Errors are a small hierarchy under `StelleError` with a stable `code` (for example `source_not_found`, `query_not_read_only`, `approval_required`). Each carries a message that says what went wrong and what to do next.
- Long operations return a job id. Jobs report progress and can be cancelled.

## 5. Approvals

Every core function is tagged with an action class:

| Class | Examples | Default |
| --- | --- | --- |
| `read` | list sources, describe a table, run a read-only query, open a PDF | Allowed |
| `write` | create a table, save a notebook, edit a PDF, save a collection | Needs approval |
| `network` | send an HTTP request, connect to a database | Needs approval |
| `destructive` | delete a file, drop a table, overwrite a source | Needs approval, every time |

How it works:

1. A call from MCP to a function that needs approval does not run it. The core stores a pending change (`.stelle/approvals/<id>.json`) with the function, arguments, a human-readable summary and a preview where possible (the SQL, the diff, the request). It returns `{status: "pending", approval_id, summary}`.
2. The web UI shows pending changes with Approve and Reject. The CLI has `stelle approvals list|approve|reject`.
3. On approval, the core runs the function and stores the result with the approval.
4. The MCP client gets the outcome with `approval_status(approval_id)`.
5. The user can allow a class (`write` or `network`, never `destructive`) for the current session from the UI. That choice is logged and expires when the server stops.

Calls from the web UI and CLI are the user's own and run directly. Nothing blocks inside an MCP call waiting for a human.

## 6. Audit log

Append-only JSON Lines at `.stelle/audit/audit.jsonl`. One line per action taken by an MCP client, plus every approval decision. Fields:

| Field | Content |
| --- | --- |
| `ts` | UTC timestamp, ISO 8601 |
| `actor` | `mcp:<client name>`, `ui` or `cli` |
| `tool` | function name |
| `args` | arguments, with secrets replaced by `secret:<name>` and large values truncated |
| `action_class` | read, write, network, destructive |
| `approval` | id, decision, decided by, decided at; or `not_required` |
| `result` | short summary: row count, status code, file written. No row data, no response bodies |
| `hashes` | SHA-256 of input and output files where files are involved |
| `prev_hash` | SHA-256 of the previous line |

`stelle audit verify` walks the chain and reports the first broken line. `stelle audit show` filters by date, tool or actor. The UI has an audit view.

UI and CLI actions are not logged by default; a setting turns that on.

## 7. Secrets

A `SecretStore` interface with `get`, `set`, `delete`, `list`. Backends:

- `keyring`: the OS keychain. Default on desktop.
- `env`: reads `STELLE_SECRET_<NAME>` variables. For servers and CI.
- `file`: an encrypted file unlocked by a passphrase. For servers without a secret service.

Config and source files refer to secrets as `secret:<name>`. Secrets are resolved in the core at the moment of use and never returned through the HTTP API, CLI output, MCP results or the audit log. Tests assert this.

## 8. Server

- FastAPI app factory `create_app(workspace, settings)`. One router per tool, mounted only if its extra is installed.
- Binds to 127.0.0.1 on port 7240 by default, or the next free port.
- **Local auth.** A random token is generated at launch and passed to the browser in the URL it opens, then kept in a cookie. Every request needs it. The server also checks `Host` and `Origin`, so a web page in another tab cannot call it.
- Serves the built UI as static files from the package.
- Large tabular results go to the UI as paged Apache Arrow IPC. Everything else is JSON.
- OpenAPI schema generated by FastAPI; the UI's typed client is generated from it with `@hey-api/openapi-ts`.

## 9. CLI

Typer app `stelle`:

```
stelle init [path]
stelle serve [--workspace path] [--port n] [--no-browser]
stelle open|stop|status [--workspace path]
stelle mcp [--tools data,api,pdf]
stelle approvals list|approve <id>|reject <id>
stelle audit show|verify
stelle secrets set|list|delete <name>
stelle data ...           # defined in the data brief
stelle api ...
stelle pdf ...
```

Output is human-readable by default and JSON with `--json`, using the same Pydantic models.

## 10. MCP server

- Official MCP Python SDK, v2 (`pip install mcp` installs 2.x; the server class is `MCPServer`). Check the current import path in the SDK README before writing code.
- Transport: stdio for local use. `stelle mcp` starts a thin process that forwards calls to the running local server, so approvals and the audit log stay in one place. If no server is running, it starts one in the background.
- Streamable HTTP mounted inside the FastAPI app for server mode later. Not needed for stage 1.
- Tool names are prefixed by tool: `data_query`, `api_send`, `pdf_extract`. `--tools` limits which groups are exposed, so the model is not handed every tool at once.
- Each tool has a short description that says when to use it and what it returns. Read-only tools say so. Tools that need approval say so and explain the pending result.
- Results are size-capped (rows and characters) with a note saying how to get more.
- Registration in Claude Code: the README shows the one-line `claude mcp add` command.

## 11. Web UI

- React 19, TypeScript, Vite, pnpm.
- `packages/ui`: shadcn/ui components on Radix, Tailwind 4, design tokens as CSS variables, light and dark themes. Every Stelle tool uses only this package for UI primitives.
- TanStack Query for server state, Zustand for UI state, TanStack Table with TanStack Virtual for grids, CodeMirror 6 for every code editor, react-resizable-panels for layout, cmdk for the command palette.
- One app shell: left navigation (Data, API, PDF, Approvals, Audit), command palette on Ctrl/Cmd+K, a pending-approvals badge.
- Use the frontend-design skill to set the visual direction once, in the design system, before building screens.
- Keyboard first: every main action has a shortcut listed in the command palette.

## 12. Quality and CI

CI minutes are shared with other projects on the same account, so CI stays lean. Standard runners are free for public repos today, but don't rely on that.

The local checks are the main gate. Run them before every push:

- Python: ruff (lint and format), pyright, pytest.
- UI: Biome, `tsc --noEmit`, Vitest.
- Licences: pip-licenses and an npm licence checker, failing on GPL, AGPL, LGPL, SSPL, BSL, Commons Clause or unknown licences. Exceptions need an entry in `docs/licence-exceptions.md` with the reason.
- Secrets: a test that runs representative calls with a known secret and asserts it appears nowhere in responses, logs or the audit file.

GitHub Actions:

- **`ci.yml`** runs the checks above in one Linux job. It triggers on pull requests to `main` and pushes to `main` only, skips changes that touch only `docs/` or Markdown files, cancels a run when a newer commit arrives on the same branch, caches uv and pnpm, and has a 15-minute timeout. Target: under 5 minutes.
- **`e2e.yml`** runs Playwright and the large-data tests. Manual trigger only, plus on release tags.
- **`release.yml`** builds and smoke-tests on Linux, Windows and macOS. Release tags only.
- No scheduled workflows, no matrix builds on ordinary pushes, no larger runners.

Releases: tagged versions, a changelog, and a short demo video per stage.

## 13. Security

- Bind to localhost only unless server mode is explicitly configured with login.
- Token, `Host` and `Origin` checks on every request (section 8).
- SQL from MCP is read-only by default (data brief).
- PDFs are untrusted input. Never execute embedded JavaScript; parse with size and recursion limits.
- Run `/security-review` before each release.

## 14. Writing

All prose follows `docs/voice.md`. Run humanizer in embedded mode on every README, doc page, UI string and commit message before committing.
