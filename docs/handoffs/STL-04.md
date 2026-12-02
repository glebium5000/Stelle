# STL-04 — Data engine: sources, read-only queries, paging and history

Issue: #6

> **Data engine in `src/stelle/data` only. No HTTP routes, CLI commands, MCP tool tweaks, profiling, explain or UI. Runs in parallel with STL-03 (#5), which owns the server, CLI and MCP folders.**

**Model:** Opus 5.5

## 1. Goal

The data workbench can load files, attach databases, run read-only SQL safely, page through large results, cancel slow queries and keep a history, all as core actions registered with the dispatcher from STL-02. Later tasks put HTTP, MCP and UI on top without changing this logic.

## 2. Context

Read first: `CLAUDE.md`, `docs/brief-data-stage1.md` (Sources, Query, MCP tools, Test data), `docs/spec-core.md` sections 3 to 5, `docs/architecture/core.md`, `docs/decisions.md`.

- **Running alongside STL-03.** That task edits `server/`, `cli/`, `mcp/` and makes three small fixes in `core/` (dispatcher result redaction, the secret-key pattern, `FileStore`). Don't touch those. You may add new files under `core/` if you need them. Both tasks will edit `pyproject.toml`, `uv.lock`, `docs/roadmap.md` and `docs/decisions.md`; that's expected and gets resolved at merge.
- STL-03 generates MCP tools from the action registry, so the actions you register here will show up in Claude Code once both are merged. Write each action's description for that reader: when to use it and what it returns.
- Confirm DuckDB 2.0 and sqlglot APIs before using them.

## 3. Scope

**Touch:** `src/stelle/data/`, new files under `src/stelle/core/` if needed (for example `jobs.py`), `tests/data/`, `scripts/fixtures/`, `pyproject.toml` under the `data` extra, docs in section 6.

### Engine

- One DuckDB database per workspace at the path `Workspace` gives. `memory_limit` and `temp_directory` come from settings, so big queries spill to disk instead of failing.
- **Read-only path.** Queries that can come from MCP go through two guards:
  1. sqlglot parses the statement in the DuckDB dialect and accepts only `SELECT`, `WITH ... SELECT`, `DESCRIBE`, `SUMMARIZE`, `EXPLAIN` and `SHOW`. One statement per call. Anything else is `query_not_read_only` with a message pointing to `data_create_table`.
  2. The query runs where it can't write: attached databases are attached `READ_ONLY`, and the workspace database is read through a read-only connection, or a separate read-only worker process if DuckDB won't open the same file twice in one process with different settings. Find out which, write a test that tries every write path (DDL, DML, `COPY`, `ATTACH`, `INSTALL`, `SET`, `PRAGMA`, `CALL`, file-writing table functions), and log the choice.
- **Jobs.** Queries run as jobs with an id, a status, elapsed time and cancel (via DuckDB's interrupt). A small generic job runner others can reuse later.
- **Results.** A finished query's result is kept in the cache folder, with the total row count. `page(result_id, offset, limit)` returns Arrow IPC bytes. Results are dropped after a configurable number or age.
- **History.** Every query: SQL, actor, start time, duration, row count, status and error code. Stored under `.stelle/`, searchable by text and filterable by date and status.

### Sources

- `sources.yaml` at the workspace root lists every source: name, kind, path or connection, link or import, options. Connection details refer to secrets as `secret:<name>`; never store a password in the file. Loading a workspace re-creates views and attachments from it.
- **Files:**
  - CSV and TSV: delimiter, quote and encoding detected; bad rows reported by line number and reason, never silently dropped.
  - Excel with python-calamine: one source per sheet, or one chosen sheet; header row option.
  - Parquet; JSON and NDJSON.
  - **Link** queries the file in place, **import** copies it into the workspace database. Parquet and CSV over 100 MB link by default.
- **Databases:** Postgres and MySQL through DuckDB's extensions, SQLite directly. Credentials resolved from the secret store at attach time. Attached read-only unless the user's own action asks otherwise.
- **Tables:** list sources and tables with row counts; describe a table (columns, types, nullability) with a 10-row sample.

### Actions

Register with the STL-02 registry, with Pydantic inputs and outputs and a one-line summary each:

| Action | Class |
| --- | --- |
| `data_list_sources` | read |
| `data_describe_table` | read |
| `data_query` (read-only path, returns the first page, total count and result id) | read |
| `data_get_page` | read |
| `data_job_status`, `data_cancel_job` | read |
| `data_history` | read |
| `data_import_file` (link or import) | write |
| `data_create_table` (save a query result as a table; any SQL allowed here since it's approved) | write |
| `data_export_result` (CSV, Parquet or Excel to a path inside the workspace) | write |
| `data_attach_database` | network |
| `data_remove_source` | destructive |

Results returned to an MCP caller are capped at 200 rows and 20,000 characters with a note on how to page. Paths must resolve inside the workspace or a folder listed in settings; anything else is refused.

### Fixtures

Generators in `scripts/fixtures/` with a fixed seed:

- `transactions` (configurable size, default 50,000 rows for tests; 5 million on request) with the planted patterns from the brief.
- `game_events` (small by default).
- `messy/`: mixed encodings, odd delimiters, quoted newlines, ragged rows, mixed types, and a multi-sheet Excel file with a merged header.
- A command to build the large Parquet file (over 4 GB) on demand. Never in tests or CI.

**Don't touch:** `server/`, `cli/`, `mcp/`, the three core files STL-03 fixes (`dispatcher.py`, `redact.py`, `secrets.py`), the UI, CI workflows.

**Dependencies (in the `data` extra):** `duckdb`, `sqlglot`, `pyarrow`, `python-calamine`, `pyyaml` or `ruamel.yaml`, and an Excel writer if DuckDB can't write `.xlsx` without downloading an extension. DuckDB's `postgres`, `mysql` and `sqlite` extensions download at runtime; say in the PR how that works offline. Check every licence on its own page.

## 4. Acceptance criteria

- Every `messy/` file either loads or gives an error naming the line and the reason.
- Linking and importing work for every file type; reopening the workspace restores every source from `sources.yaml`.
- `data_query` refuses every write path in the test list, through both guards independently (test each guard with the other disabled).
- A query over the 5-million-row fixture with a group-by completes with `memory_limit` set to 512 MB, and `page()` returns any slice without loading the full result into Python. Mark this test `slow`; it doesn't run in CI.
- Cancelling a long query stops it within a second and records `cancelled` in history.
- Postgres, MySQL and SQLite attach and query read-only, with the password from the secret store and absent from `sources.yaml`, history, the audit log and errors. Postgres and MySQL tests use `docker-compose.test.yml`, are marked `db`, and are skipped when the databases aren't running. They don't run in CI.
- From an `mcp:test` actor, the read actions run, the write and network ones return pending, and `data_remove_source` always does.
- `uv run poe check` passes and CI stays under 5 minutes, so the default test run uses small fixtures only.

## 5. Tests

Unit tests per module under `tests/data/`, the guard tests above, fixture generator tests (same seed gives the same file), and dispatcher-level tests for each action.

## 6. Finish by

Open a PR titled `STL-04: data engine, sources and read-only queries` starting with `Closes #<this issue>`, and **don't merge it**. Update `docs/roadmap.md` (STL-04 to "In review"), log decisions in `docs/decisions.md` under STL-04 (read-only mechanism, result cache format and limits, history storage, extension handling, the Excel writer), add `docs/architecture/data-engine.md`, and save this brief as `docs/handoffs/STL-04.md`. Run humanizer on the new docs.
