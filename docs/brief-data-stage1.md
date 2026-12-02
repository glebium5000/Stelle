# Data workbench, stage 1 brief

Stage 1 delivers a workbench you can use every day: load data, explore it, query it in SQL, chart the results, keep the work in notebooks, and let Claude do the same through MCP with every action approved and logged. The shared core from `docs/spec-core.md` is built in the same stage.

## Scope

### Sources

- Import files: CSV and TSV (delimiter and encoding detected, bad rows reported, not silently dropped), Excel (python-calamine), Parquet, JSON and NDJSON.
- Files can be linked (queried in place) or imported (copied into the workspace database). Large Parquet and CSV files are linked by default.
- Attach databases: Postgres and MySQL through DuckDB's extensions, SQLite directly. Credentials come from the secret store.
- `sources.yaml` lists every source with its path or connection, so a workspace can be rebuilt on another machine.

### Explore

- Schema browser: sources, tables, columns, types, row counts.
- Profile on import, computed in SQL with DuckDB `SUMMARIZE` plus extra queries: type, null rate, distinct count, min, max, mean, quantiles, top values, a small histogram per column, and flags for likely issues (mostly null, a single value, mixed types in text, outliers by IQR).
- Profiles are cached and shown beside the results grid.

### Query

- SQL editor (CodeMirror 6) with DuckDB dialect highlighting, completion for table and column names, and formatting via sqlglot.
- Results grid on TanStack Table with virtual scrolling. Results are paged from the server as Arrow; the browser never holds more than a few pages.
- Sort, filter and hide columns on the result. Export a full result to CSV, Parquet or Excel.
- Query history per workspace, searchable, with duration and row count.
- Cancel a running query.
- DuckDB `memory_limit` and `temp_directory` set from workspace settings, so large queries spill to disk instead of failing.

### Explain

- An Explain button on any query. Without AI, it uses the sqlglot parse tree to show which tables and columns are read, the joins and their keys, filters, groupings and the output columns, each linked to its part of the SQL.
- The same breakdown is available to Claude through MCP (`data_explain_sql`), so Claude can describe a query in plain English on top of it.
- This is the start of the teaching mode. Stage 2 adds step-by-step explanations and suggested rewrites.

### Notebooks

- A notebook is a Markdown file in `notebooks/`. Cells are fenced code blocks with attributes:

  ````
  ```sql {#monthly_revenue}
  select date_trunc('month', ts) as month, sum(amount) as revenue
  from transactions group by 1 order by 1
  ```
  ````

  Prose between cells is ordinary Markdown. Charts are `vega-lite` blocks that reference a cell by id. Outputs are not stored in the file; they are cached in `.stelle/cache`.
- A SQL cell with an id becomes a view that later cells can query by that name.
- SQL cells rerun automatically when a cell they read from changes. Dependencies come from sqlglot's table references. Cycles are reported as errors.
- Python cells run in one kernel process per notebook with access to the DuckDB connection and pandas or Polars. They rerun only when you run them. Fully reactive Python cells are stage 2.
- The file must stay readable on GitHub and round-trip without changes: open, save, diff shows nothing.

### Charts

- Line, bar, scatter, histogram, heatmap and box plot, built from a result with a small form (x, y, colour, aggregation).
- Stored as Vega-Lite specs in the notebook. Exported as PNG or SVG.

### MCP tools

All read-only unless marked. Results are capped at 200 rows and 20,000 characters, with a note on how to page.

| Tool | Does | Class |
| --- | --- | --- |
| `data_list_sources` | Sources and tables with row counts | read |
| `data_describe_table` | Columns, types, and a sample of 10 rows | read |
| `data_profile_table` | Cached or fresh profile | read |
| `data_query` | Runs a read-only query, returns capped rows and the total count | read |
| `data_explain_sql` | Parse-tree breakdown of a query | read |
| `data_list_notebooks`, `data_read_notebook` | Notebook files | read |
| `data_propose_cell` | Adds or changes a cell in a notebook | write, needs approval |
| `data_import_file` | Imports or links a file as a source | write, needs approval |
| `data_create_table` | Saves a query result as a table | write, needs approval |

`data_query` is read-only twice over. First, sqlglot must parse the statement as `SELECT`, `WITH ... SELECT`, `DESCRIBE`, `SUMMARIZE` or `EXPLAIN`; anything else returns `query_not_read_only` and suggests `data_create_table`. Second, the query runs where it cannot write: attached databases are attached `READ_ONLY` for MCP, and the workspace database is read through a read-only connection. DuckDB may refuse to open the same file twice in one process with different settings; if so, run MCP queries in a separate read-only worker process. Settle this in session 4 with a test that tries every write path.

### UI

- Data section in the app shell: source list and schema browser on the left, editor and results in the centre, profile panel on the right, all resizable.
- Notebook view with cells, run buttons, dependency indicators, and inline charts.
- Approvals and Audit views from the core.

## Test data

All fixtures are generated by scripts in `scripts/fixtures/` with a fixed seed, so they carry no licence questions and can be rebuilt.

- `transactions`: about 5 million synthetic card and transfer transactions with customers, merchants, countries and timestamps. Plant patterns now (bursts, round amounts, shared devices, rapid in-and-out) so stage 2's fraud features have something to find.
- `game_events`: synthetic player sessions, purchases and level progress, for stage 2 cohorts and funnels.
- `messy/`: CSVs with mixed encodings, odd delimiters, quoted newlines, ragged rows and mixed types; an Excel file with several sheets and merged headers.
- A Parquet file over 4 GB, to prove queries spill to disk on a machine with less memory.
- A Postgres and a MySQL container in `docker-compose.test.yml`, seeded from the same data.

A real public dataset for the demo is optional. If used, check its terms and record them in `docs/datasets.md`.

## Done when

- `uv tool install` from the repo, then `stelle serve`, opens a working workbench on Windows, macOS and Linux.
- Every source type above imports, and every `messy/` fixture either loads or gives a clear error naming the row and reason.
- A query over the 4 GB Parquet file with a group-by completes with `memory_limit` set to 2 GB.
- The grid scrolls through a 5-million-row result without the browser tab growing past a few hundred MB.
- A notebook round-trips byte for byte, and changing an upstream SQL cell reruns the cells below it.
- From Claude Code, with `stelle mcp` registered, Claude can list sources, profile a table, run a query, explain it, and propose a notebook cell. The proposal appears in Approvals, and approving it updates the notebook.
- A write or DDL statement sent through `data_query` is refused.
- `stelle audit verify` passes, and editing any line of the audit file makes it fail.
- The secrets test passes: a database password never appears in responses, logs or the audit file.
- CI is green, including the licence check.
- README and docs pass through humanizer and read like `docs/voice.md`.
- A demo video of two to three minutes, and a tagged release `v0.1.0`.

## Out of scope for stage 1

Data preparation steps and lineage, fraud and games modules, statistics, the network view, reactive Python cells, dashboards, scheduling, report export, snapshots, metrics, and an in-app AI chat. These are stages 2 and 3.

## Session plan

Each session is one Claude Code run on one GitHub issue, titled `STL-NN — <task>` and labelled `stelle`. The issue holds the full brief for that session. Each ends with a pull request that closes the issue, left unmerged for review.

| # | Session | End state | Model |
| --- | --- | --- | --- |
| STL-01 | Repo scaffold | Layout from the spec, Python and UI tooling, CI with lint, types, tests and licence check, empty `stelle` CLI | Opus 5.5 |
| STL-02 | Core | Workspace, settings, errors, SecretStore with three backends, audit log with verify, approval queue, all with tests | Fable 5.2 |
| STL-03 | Server, CLI, MCP skeleton | App factory, local token auth with Host and Origin checks, approvals and audit endpoints, `stelle mcp` with one ping tool working in Claude Code | Opus 5.5 |
| STL-04 | Data engine | Sources registry, file import and linking, database attach, read-only query path, Arrow paging, cancel, history | Opus 5.5 |
| STL-05 | Profiling and explain | Profile queries and cache, sqlglot explain breakdown, fixture generators | Opus 5.5 |
| STL-06 | UI shell and design system | Design direction set with frontend-design, `packages/ui`, app shell, Data view with schema browser, editor, grid and profile panel | Opus 5.5 |
| STL-07 | Notebooks and charts | File format with round-trip tests, cell execution, SQL dependency reruns, Python kernel, Vega-Lite charts | Fable 5.2 |
| STL-08 | MCP data tools | All tools in the table, approvals and audit views in the UI, end-to-end test from a scripted MCP client | Opus 5.5 |
| STL-09 | Hardening and release | Performance tests on large data, Playwright suite, `/security-review`, docs through humanizer, demo, `v0.1.0` | Opus 5.5 |

STL-04 and STL-06 can run in parallel once STL-03 is merged, since they touch different folders.
