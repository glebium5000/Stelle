# STL-05 — Profiling, explain and schema

Issue: #9

> **Back end only, in `src/stelle/data` plus one fix in `core/redact.py`. No server routes, CLI or UI. Runs in parallel with STL-06, which owns `server/`, `cli/` and `ui/`.**

**Model:** Opus 5.5

## 1. Goal

The data engine can profile any table and explain any SQL statement in a structured way that the UI and Claude can both use. Profiling tells you what's in the data before you query it. Explain is the start of the teaching mode: it breaks a query into what it reads, joins, filters, groups and returns, each part tied to its place in the SQL.

## 2. Context

Read first: `CLAUDE.md`, `docs/brief-data-stage1.md` (Explore, Explain, MCP tools), `docs/architecture/data-engine.md`, `docs/decisions.md` (STL-03 and STL-04 reviews).

- The dispatcher returns outputs as redacted JSON, not model objects. Tests validate the JSON against the output model.
- Actions you register show up in Claude Code automatically. Their docstrings are the tool descriptions.
- STL-06 runs at the same time and builds the UI. It won't call your new actions yet; STL-08 wires them into the UI. Keep output models stable and documented so that's easy.

## 3. Scope

**Touch:** `src/stelle/data/` (new modules such as `profile.py` and `explain.py`), `src/stelle/core/redact.py`, `tests/data/`, `tests/core/`, docs in section 6.

### Profiling: `data_profile_table` (read)

- Per column: type, null count and rate, distinct count (approximate above 1 million rows, and say so), min, max, mean and standard deviation for numbers, quartiles, the 10 most common values with counts, and a 20-bin histogram for numeric and date columns.
- Flags, each with a one-line reason: mostly null (over 90%), a single value, text that is mostly numbers or dates, outliers by the 1.5 × IQR rule (with the count), and high cardinality text that looks like an id.
- Built on DuckDB's `SUMMARIZE` plus targeted queries. Tables over 10 million rows (configurable) are profiled on a reservoir sample, and the output says it's a sample and how big.
- Cached under `.stelle/cache/` and keyed on the source's fingerprint: file size and modification time for linked files, row count and schema hash for tables. A `refresh` argument forces a new profile.
- After `data_import_file` succeeds, a profile job starts in the background. If it fails, the import still succeeds and the failure is recorded on the job.
- Runs as a job like queries do, so it can be cancelled.

### Explain: `data_explain_sql` (read; it parses, it never runs anything)

Parse with sqlglot in the DuckDB dialect, qualify names against the workspace catalog, and return:

- Statement type, and each CTE with its own breakdown.
- Tables read, with alias and which source each comes from.
- Columns read, per table.
- Joins: type, the two sides, and the join condition or keys.
- Filters: `WHERE` split on top-level `AND`, and `HAVING` separately.
- Grouping, aggregates, window functions (with partition and order), ordering, limit and offset, set operations, subqueries.
- Output columns with their expression and the input columns they come from (sqlglot lineage).
- Every item carries its start and end character position in the original SQL, so the UI can highlight it.
- Each item has a short plain-English sentence generated from a template, for example "Keeps rows where `amount` is over 1000." No AI involved.
- Unknown tables or columns are warnings in the output, not errors. A statement that doesn't parse returns the parser's message and position.

Test it on a corpus of at least 25 queries in `tests/data/explain_corpus/`: joins of every type, nested CTEs, window functions, correlated subqueries, `UNION`, `SELECT *` expansion, `GROUP BY ALL`, DuckDB's `QUALIFY` and friendly SQL. Each query has a reviewed expected output (snapshot).

### Small helpers for the UI and Claude

- `data_format_sql` (read): pretty-prints SQL in the DuckDB dialect with sqlglot. If sqlglot would drop comments, return the SQL unchanged with a note instead.
- `data_schema` (read): every source, table and column with types and row counts in one call, for the schema browser and editor autocomplete. Capped for MCP callers like other results.

### Fix in `core/redact.py`

From the STL-03 review: plural credential names must match by key again. `access_tokens`, `refresh_tokens`, `id_tokens`, `api_keys`, `passwords`, `secrets` and `client_secrets` match; `max_tokens`, `token_count`, `tokens_used`, `total_tokens` and `prompt_tokens` don't. Extend the table-driven test to cover both lists.

**Don't touch:** `server/`, `cli/`, `mcp/`, `ui/`, `core/` other than `redact.py`, CI workflows.

**Dependencies:** none expected; sqlglot and DuckDB are already in. If you need one, check its licence on its own page.

## 4. Acceptance criteria

- Profiling the 50,000-row `transactions` fixture finds the planted patterns that show up per column (round amounts as top values, the burst period in the timestamp histogram) and finishes in under 5 seconds.
- A second profile of an unchanged source comes from the cache; changing the file or table invalidates it.
- Every query in the explain corpus matches its snapshot. Positions highlight the right text: a test slices the SQL at each item's span and checks it.
- `data_explain_sql` on `DROP TABLE x` explains it and runs nothing; the table is still there afterwards.
- The redaction tests pass for both lists of keys.
- `uv run poe check` passes and CI stays under 5 minutes.

## 5. Tests

Unit tests per module, the explain corpus snapshots, cache invalidation tests, and dispatcher-level tests for each new action, including from an `mcp:test` actor.

## 6. Finish by

Open a PR titled `STL-05: profiling, explain and schema` starting with `Closes #<this issue>`, and **don't merge it**. Update `docs/roadmap.md`, log decisions in `docs/decisions.md` under STL-05, add the profile and explain output formats to `docs/architecture/data-engine.md`, and save this brief as `docs/handoffs/STL-05.md`. Run humanizer on the new docs.
