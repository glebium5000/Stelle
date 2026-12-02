# Data engine

`src/stelle/data` loads files, attaches databases, runs read-only SQL, pages through results, cancels slow queries and keeps a history. Every capability is a core action registered with the dispatcher, so HTTP routes, CLI commands and MCP tools call it through `Dispatcher.call`.

Importing `stelle.data` registers the actions. Each workspace gets one `DataEngine`, created on the first data action and reused after that.

## Modules

| Module | What it holds |
| --- | --- |
| `actions.py` | The twelve `data_*` actions and their docstrings, which MCP clients see as tool descriptions |
| `models.py` | Pydantic inputs and outputs for the actions |
| `engine.py` | `DataEngine`: sources, queries, paging, export, and the engine for each workspace |
| `database.py` | The workspace DuckDB file, its read-only and read-write instances, and the lock between them |
| `guard.py` | The sqlglot read-only check |
| `sources.py` | The `sources.yaml` model and the path rules |
| `files.py` | File kinds, encodings, CSV dialects, bad rows and Excel conversion |
| `results.py` | The Arrow result cache |
| `history.py` | Query history in SQLite |
| `export.py` | CSV, Parquet and Excel writers |

`core/jobs.py` holds the job runner. Nothing in it is specific to data, so other tools can use it.

## Actions

| Action | Class | Does |
| --- | --- | --- |
| `data_list_sources` | read | Sources and their tables, with row counts |
| `data_describe_table` | read | Columns, types, nullability, row count and 10 sample rows |
| `data_query` | read | Runs one read-only statement and returns the first page, the total and a result id |
| `data_get_page` | read | Another page of a result |
| `data_job_status` | read | Status of a running query |
| `data_cancel_job` | read | Stops a running query |
| `data_history` | read | Searches past queries |
| `data_import_file` | write | Links or imports a file |
| `data_create_table` | write | Saves a query result as a table; any SQL is allowed |
| `data_export_result` | write | Writes a result to CSV, Parquet or Excel |
| `data_attach_database` | network | Attaches Postgres, MySQL or SQLite |
| `data_remove_source` | destructive | Drops a source's view or table, detaches it, deletes cached copies |

Results returned to an MCP caller are capped at 200 rows and 20,000 characters of row JSON. Cells longer than 2,000 characters are cut. When the cap trims a page, the page is marked `truncated` and the note gives the next offset for `data_get_page`. UI and CLI callers get up to 10,000 rows per page.

## The read-only path

`data_query` passes two guards. Each one refuses every write path in `tests/data/test_readonly.py` with the other switched off.

### Guard 1: the parser

Guard 1 parses the SQL with sqlglot in the DuckDB dialect. It accepts one statement: `SELECT`, `WITH ... SELECT`, `VALUES`, set operations of those, `DESCRIBE`, `SUMMARIZE`, `EXPLAIN` and `SHOW`. sqlglot parses `EXPLAIN` and most `SHOW` forms as a generic command, so the guard checks the statement after `EXPLAIN` the same way and accepts only plain `SHOW` targets. It walks the whole tree for write nodes and refuses functions that change state or run SQL from a string (`query`, `checkpoint`, `json_execute_serialized_sql`, `enable_*`, `disable_*` and others). Anything it can't parse is refused. The error is `query_not_read_only` and points to `data_create_table`.

### Guard 2: the read-only instance

Guard 2 is where the query runs. DuckDB won't open one file twice in a process with different settings:

```
Can't open a connection to same database file with a different configuration than existing connections
```

A second process can't help either, because a process holding the file read-write locks every other process out. So Stelle never holds both. Queries run in a read-only instance. A write waits for running queries to finish, closes that instance, opens the file read-write, does its work and closes it. The next query reopens the read-only instance.

Before any query reaches the read-only instance, it is set up like this:

1. `access_mode = READ_ONLY`, `autoinstall_known_extensions = false`, `autoload_known_extensions = false`, plus `memory_limit` and `temp_directory` from settings.
2. Extensions for attached databases are loaded and the databases attached `READ_ONLY`.
3. `allowed_paths` is set to the files that linked sources read.
4. `enable_external_access = false` stops every other file access: `COPY TO`, `EXPORT DATABASE`, `ATTACH`, `INSTALL`, `LOAD`, and reading any file that isn't a source.
5. `lock_configuration = true` refuses `SET`, `RESET` and setting pragmas.

Spilling to `temp_directory` still works with external access off. DuckDB's own temp files don't count.

Some statements get past guard 2 because they touch only the query's session or what the instance can see: `DETACH` of an attached database, `USE`, `SET search_path`, `SET VARIABLE`, `write_log`, temp tables and macros. None of them changes data or writes a file. Guard 1 refuses all of them.

Errors from guard 2 come back as `query_not_read_only` too.

## Reads, writes and the lock

`Database` holds a readers-writer lock. Each query takes a read slot and its own cursor on the shared read-only instance. A write takes the lock exclusively and waits up to 30 seconds for running queries; after that it fails with `database_busy` and suggests cancelling. Writers waiting for the lock go first, so a stream of queries can't hold one off.

`data_import_file`, `data_create_table`, `data_attach_database` and `data_remove_source` run in the read-write instance. Imports run in one transaction, so an Excel file with a bad sheet leaves nothing behind.

## Jobs

Every query is a job in `JobRunner`: an id (`job_` plus 12 hex characters), a status (`queued`, `running`, `done`, `failed`, `cancelled`), elapsed time and a result. Four run at once. The runner keeps the last 200 finished jobs in memory, so ids last until the server restarts.

`data_query` starts the job and waits up to `wait_seconds` (10 by default, 60 at most). A query that finishes in time returns its first page. One that doesn't returns `status: "running"` and the job id.

Cancel calls DuckDB's `interrupt()` on the query's cursor, and the result writer checks for a cancel between batches. In the tests a cancelled query stops in well under a second and its history entry says `cancelled`.

## Results

A finished query streams from DuckDB's Arrow reader into `.stelle/cache/results/<id>.arrow`, an Arrow IPC file of zstd-compressed record batches of up to 65,536 rows. `<id>.json` beside it holds the columns with their DuckDB types, the total row count and the row where each batch starts.

`page(result_id, offset, limit)` memory-maps the file and reads only the batches the slice overlaps. `page_ipc` returns the slice as Arrow IPC stream bytes for the HTTP API. The slow test pages through a 5-million-row result and checks each page grows Arrow's memory by less than 50 MB.

Results are dropped when there are more than `[data] max_results` (50) or they're older than `[data] max_result_age_hours` (24). Pruning runs when the engine starts and after every new result. Ids are `res_` plus 12 hex characters; anything else is treated as not found.

## History

`.stelle/data/history.sqlite`, using the standard library's `sqlite3` in WAL mode. One row per query and per `data_create_table`: kind, SQL, actor, start time, duration, row count, status (`done`, `failed`, `cancelled`, `refused`), error code, job id and result id. SQL is passed through the core redactor before it's stored.

`data_history` searches by text (a case-insensitive `LIKE`, with `%` and `_` taken literally), status and date range, newest first.

## Sources

`sources.yaml` at the workspace root lists every source:

```yaml
sources:
- name: transactions
  kind: parquet
  path: data/transactions.parquet
  mode: link
- name: suppliers
  kind: csv
  path: data/suppliers.csv
  mode: import
  options:
    delimiter: ;
    header: true
    skip: 0
    quote: '"'
    encoding: cp1252
- name: crm
  kind: postgres
  connection:
    host: db.internal
    port: 5432
    database: crm
    user: analyst
    password: secret:crm_pg
- name: bursts
  kind: table
  sql: SELECT * FROM transactions WHERE planted_pattern = 'burst'
```

Kinds are `csv`, `tsv`, `excel`, `parquet`, `json`, `ndjson`, `postgres`, `mysql`, `sqlite` and `table`. Paths inside the workspace are stored relative to it. A `password` must be a `secret:<name>` reference; the file fails to load otherwise.

Machine state for sources (fingerprints of linked files, row counts, skipped rows, cached copies) lives in `.stelle/data/state.json`.

When the engine starts, it reads `sources.yaml` and rebuilds the workspace database from it: views for linked files, tables for imported files that are missing, tables from `sql` that are missing, and attachments. A source that fails is marked `unavailable` with the reason in `data_list_sources`; the others still load.

### Files

Link creates a view that reads the file in place. Import copies it into a table. Parquet and CSV files over 100 MB link by default; everything else imports.

For CSV and TSV, the encoding is detected in Python: a UTF-8 or UTF-16 byte order mark, then a strict UTF-8 check of the whole file (the first 8 MB for larger ones), then cp1252, then Latin-1. Files that aren't UTF-8 are copied to UTF-8 in `.stelle/cache/sources/`, because DuckDB needs an extension for most other encodings. DuckDB's `sniff_csv` finds the delimiter, quote, header and column types, with bad rows ignored while sniffing so a few ragged lines don't hide the dialect. Files up to 100 MB are sampled whole.

Then the file is read once with `store_rejects`. Each bad row is reported with its line number as a text editor counts lines (worked out from DuckDB's byte offset, so quoted newlines count) and DuckDB's reason. With any bad rows the import fails with `file_has_bad_rows`, naming up to five. With `skip_bad_rows` the rest loads, and the count and the first 20 bad rows come back in the result.

The detected dialect is saved in `options`, so a reload reads the file the same way. Column types are sniffed again on reload.

Excel files are read with python-calamine. Without a sheet, every sheet becomes its own source, named `<file>_<sheet>`. `header_row` picks the row with column names, and `header_rows` joins stacked header rows, filling merged cells across the columns they span. Each column's type comes from its cells: whole numbers become `BIGINT`, numbers `DOUBLE`, dates and datetimes their types, mixed columns text. The sheet is written to Parquet for DuckDB to read. A linked sheet keeps that Parquet in `.stelle/cache/sources/` and rebuilds it when the file changes.

Parquet uses `read_parquet`. JSON uses `read_json` with format detection, and NDJSON uses it with `format = 'newline_delimited'`.

### Databases

Postgres and MySQL attach through DuckDB's extensions, SQLite through DuckDB's sqlite extension. The password is resolved from the secret store at attach time and goes into a temporary DuckDB secret, so it never appears in an `ATTACH` string. Error messages pass through the redactor and have the password replaced before they leave the engine.

Databases attach `READ_ONLY` in both instances. A user can attach one writable from the UI or CLI (`read_only: false`), which affects only the read-write instance; MCP clients can't.

Attachments are made again every time an instance opens, since DuckDB keeps them per instance.

### Tables from queries

`data_create_table` runs `CREATE TABLE <name> AS <sql>` in the read-write instance and records the SQL in `sources.yaml`. Names can't clash with an existing source or table; replacing one means removing it first, which is destructive and always needs approval.

## Paths

Every path an action takes, and every path in `sources.yaml`, has to resolve, after following symlinks, inside the workspace or a folder in `[data] allowed_folders`. Paths inside `.stelle/` are refused. Exports never overwrite a file.

## Extensions offline

DuckDB downloads the `postgres`, `mysql` and `sqlite` extensions from `extensions.duckdb.org` the first time `data_attach_database` needs one, into `~/.duckdb/extensions`. After that they load from disk, so attaching works offline. Without the extension and without a connection, the attach fails with `attach_failed` and says to connect once. Reopening a workspace only loads extensions, never downloads them.

## Tests

`tests/data/` covers each module, the guards, every action through the dispatcher, and the fixture generators.

- The default run uses the 50,000-row transactions fixture and small files, and takes about half a minute.
- `uv run pytest -m slow` runs the 5-million-row test with `memory_limit = 512MB`. It never runs in CI.
- `uv run pytest -m db` runs the Postgres and MySQL tests against `docker-compose.test.yml`. They skip when the databases or extensions aren't there.

## Fixtures

`scripts/fixtures/` generates the test data with a fixed seed; the same seed gives byte-identical files. `scripts/make_fixtures.py` builds them from the command line:

```
uv run python scripts/make_fixtures.py transactions --rows 5000000 --out data/tx.parquet
uv run python scripts/make_fixtures.py game-events --out data/game_events.parquet
uv run python scripts/make_fixtures.py messy --out data/messy
uv run python scripts/make_fixtures.py big-parquet --out data/big.parquet
```

`transactions` and `game_events` are built in DuckDB from hashes of the row number and seed, on one thread so row groups come out the same every time. Each block of 1,000 transactions plants a burst, round amounts, shared devices and rapid in-and-out transfers, labelled in `planted_pattern`. `big-parquet` writes uncompressed transactions until the file passes 4.3 GB.
