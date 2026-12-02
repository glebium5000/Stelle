# STL-06 — Design system, app shell and Data view

Issue: #10

> **Design system, app shell and the Data view, plus the server routes and CLI commands they need. No profiling or explain screens, no approvals or audit screens: those are STL-08. Runs in parallel with STL-05, which owns `src/stelle/data`.**

**Model:** Opus 5.5

## 1. Goal

Stelle opens in the browser as a real tool. You can browse sources and tables, write SQL with autocomplete, run it, scroll through millions of rows, sort and filter the result, cancel a slow query, reuse past queries and import a file. The design system it's built on is the one the API client and PDF toolkit will use later.

## 2. Context

Read first: `CLAUDE.md`, `docs/spec-core.md` sections 8 and 11, `docs/brief-data-stage1.md` (Query, UI), `docs/architecture/security.md`, `docs/voice.md`, and the vendored skills in `.claude/skills/` (frontend-design and humanizer).

- The UI only talks to the local server. All data work goes through the existing data actions over `POST /api/actions/{name}`.
- STL-05 adds profiling, explain, `data_format_sql` and `data_schema` at the same time. Don't depend on them; use `data_list_sources` and `data_describe_table` for the schema tree and autocomplete. STL-08 switches over and adds the profile and explain panels.

## 3. Scope

**Touch:** `ui/`, `src/stelle/server/`, `src/stelle/cli/`, `tests/server/`, `tests/cli/`, `.github/workflows/e2e.yml` (add the Playwright job), docs in section 6.

### Design first

Before building screens, use the frontend-design skill to set a direction and write it to `docs/design.md`:

- **Who it's for:** analysts, compliance and fraud investigators, and developers working with real data for hours at a time.
- **What it should feel like:** dense but calm; keyboard first; numbers easy to read and compare; nothing decorative competing with the data.
- **What to avoid:** the generic looks the skill lists. Don't spend the design on a brand moment; spend it on how data reads.
- A token set in `ui/packages/ui`: colours (light and dark), type scale with a tabular-figures setting for numbers, spacing, radii, shadows and focus styles, as CSS variables used through Tailwind 4.

### `ui/packages/ui`

shadcn/ui components on Radix, restyled with the tokens: button, input, select, checkbox, dialog, dropdown menu, tabs, tooltip, toast, badge, resizable panels, command palette (cmdk), a tree view and a data grid built on TanStack Table and TanStack Virtual. The rest of the app imports only from this package.

### App shell

- Left navigation with Data. Add API and PDF only when they exist. A pending-approvals count in the shell, from `GET /api/approvals`, linking to a plain list for now.
- Command palette on Ctrl/Cmd+K listing every action with its shortcut.
- Light and dark themes, following the system setting with an override.
- Keyboard focus visible everywhere; usable at 1280 px wide and up.

### Data view

- **Sources panel:** tree of sources, tables and columns with types and row counts; refresh; an "Add source" dialog for files (a path inside the workspace, picked from a list of data files found there, link or import) and databases (kind, connection fields, a password field that saves to the secret store and sends only `secret:<name>`).
- **Editor:** CodeMirror 6 with SQL highlighting, autocomplete for table and column names, Ctrl/Cmd+Enter to run the statement under the cursor or the selection, and several editor tabs that persist per workspace.
- **Results:** the grid fetches pages as Arrow and decodes them with apache-arrow (Apache-2.0). It keeps at most three pages in memory. Running state shows elapsed time with a Cancel button; finished state shows row count and duration. Errors show the code and message, with the bad part of the SQL highlighted if the error gives a position.
- **Sort and filter** run on the server by wrapping the query (`SELECT * FROM (<query>) ORDER BY ...`), so they work on the whole result, not just the visible page. Hiding columns is client-side.
- **Export** the full result to CSV, Parquet or Excel through `data_export_result`.
- **History** panel from `data_history`: search, filter by status, click to open in a new editor tab.

### Server and CLI

- `GET /api/data/results/{result_id}/pages?offset=&limit=` returning Arrow IPC (`application/vnd.apache.arrow.stream`). UI and CLI tokens only; the MCP token gets 403.
- `GET /api/workspace/files` listing data files inside the workspace (CSV, TSV, Excel, Parquet, JSON, NDJSON, SQLite) with size and modified time. UI token only.
- `stelle stop`: stops the server for a workspace using `server.json`, gracefully, then removes the file.
- `stelle open`: asks the running server for a fresh one-time UI login link (`POST /api/session/ui-link`, CLI token only) and opens the browser with it.
- The built UI ships inside the Python package: `pnpm -C ui build` writes to the server's static folder, the wheel includes it, and the README says how to build it from source.

**Don't touch:** `src/stelle/data/`, `src/stelle/core/`, `src/stelle/mcp/`, `ci.yml`.

**Dependencies:** shadcn/ui components (copied in, MIT), Radix, cmdk, CodeMirror 6, TanStack Table and Virtual, apache-arrow, react-resizable-panels, Playwright (dev). Check each licence on its own page; the licence check must stay green.

## 4. Acceptance criteria

- `stelle init demo`, copy in the `transactions` fixture, `stelle serve`: you can add it as a source, see it in the tree, autocomplete its columns, run a group-by, and scroll the 50,000-row result smoothly.
- With the 5-million-row fixture, scrolling to the end keeps the browser tab under 500 MB and never holds more than three pages.
- Sorting by a column sorts the whole result, checked by the first and last rows.
- Cancel stops a long query within a second and the history shows it as cancelled.
- The database dialog never sends a password in an action call; the audit log and `sources.yaml` show only `secret:<name>`.
- `stelle stop` and `stelle open` work against a running server and fail with a clear message when none is running.
- The MCP token gets 403 on the pages, files and ui-link routes.
- A Playwright test (open, add source, run query, see rows, sort) passes in the manual E2E workflow. It doesn't run in `ci.yml`.
- Screenshots of the Data view in light and dark at 1440 px saved in `docs/screenshots/stl-06/` and shown in the PR.
- `uv run poe check` passes and `ci.yml` stays under 5 minutes.

## 5. Tests

Vitest for components and the data fetching layer (page cache, sort and filter wrapping, error display), server tests for the new routes with all three tokens, CLI tests for `stop` and `open`, and the Playwright test.

## 6. Finish by

Open a PR titled `STL-06: design system, app shell and Data view` starting with `Closes #<this issue>`, and **don't merge it**. Update `docs/roadmap.md`, log decisions in `docs/decisions.md` under STL-06 (design direction, component choices, how the UI is packaged), write `docs/design.md`, add a "Getting started" section to the README with install, `stelle serve` and the Claude Code setup, and save this brief as `docs/handoffs/STL-06.md`. Run humanizer on all new prose, including UI text.
