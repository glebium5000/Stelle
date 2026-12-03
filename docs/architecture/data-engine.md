# Data engine

`src/stelle/data` loads files, attaches databases, runs read-only SQL, pages through results, cancels slow queries, keeps a history, profiles tables and explains SQL. Every capability is a core action registered with the dispatcher, so HTTP routes, CLI commands and MCP tools call it through `Dispatcher.call`.

Importing `stelle.data` registers the actions. Each workspace gets one `DataEngine`, created on the first data action and reused after that.

## Modules

| Module | What it holds |
| --- | --- |
| `actions.py` | The sixteen `data_*` actions and their docstrings, which MCP clients see as tool descriptions |
| `models.py` | Pydantic inputs and outputs for the actions |
| `engine.py` | `DataEngine`: sources, queries, paging, export, and the engine for each workspace |
| `database.py` | The workspace DuckDB file, its read-only and read-write instances, and the lock between them |
| `guard.py` | The sqlglot read-only check |
| `sources.py` | The `sources.yaml` model and the path rules |
| `files.py` | File kinds, encodings, CSV dialects, bad rows and Excel conversion |
| `results.py` | The Arrow result cache |
| `history.py` | Query history in SQLite |
| `export.py` | CSV, Parquet and Excel writers |
| `catalog.py` | Every table and view with its columns and source, for explain and `data_schema` |
| `profile.py` | Column profiles: `SUMMARIZE`, the targeted queries and the flags |
| `explain.py` | The sqlglot breakdown behind `data_explain_sql` |
| `formatting.py` | `data_format_sql` |

`core/jobs.py` holds the job runner. Nothing in it is specific to data, so other tools can use it.

`notebooks/` is a package of its own, with six more actions. See [notebooks.md](notebooks.md).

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
| `data_schema` | read | Every source with its kind and whether it is linked or imported, and every table and column, with types and row counts |
| `data_profile_table` | read | A cached or fresh profile of a table |
| `data_explain_sql` | read | The parts of a statement, each tied to its place in the SQL. Runs nothing |
| `data_format_sql` | read | Pretty-prints SQL |
| `data_import_file` | write | Links or imports a file |
| `data_create_table` | write | Saves the result of one read-only query as a table |
| `data_export_result` | write | Writes a result to CSV, Parquet or Excel |
| `data_attach_database` | network | Attaches Postgres, MySQL or SQLite |
| `data_remove_source` | destructive | Drops a source's view or table, detaches it, deletes cached copies |

Results returned to an MCP caller are capped at 200 rows and 20,000 characters of row JSON. Cells longer than 2,000 characters are cut. When the cap trims a page, the page is marked `truncated` and the note gives the next offset for `data_get_page`. UI and CLI callers get up to 10,000 rows per page.

`data_schema`, `data_profile_table` and `data_explain_sql` keep their MCP results under 20,000 characters too. The schema leaves out columns for tables at the end and says to call `data_describe_table` for them. A profile drops its histograms first, then columns from the end, and says to pass `columns` for the rest. Explain drops positions first (`start` and `end` become null and column `references` empty), then the column reads, then the last items of the longest lists, and says what it left out in `note`. The UI and CLI always get everything.

## The read-only path

`data_query` passes two guards. Each one refuses every write path in `tests/data/test_readonly.py` with the other switched off.

### Guard 1: the parser

Guard 1 parses the SQL with sqlglot in the DuckDB dialect. It accepts one statement: `SELECT`, `WITH ... SELECT`, `VALUES`, set operations of those, `DESCRIBE`, `SUMMARIZE`, `EXPLAIN` and `SHOW`. sqlglot parses `EXPLAIN` and most `SHOW` forms as a generic command, so the guard checks the statement after `EXPLAIN` the same way and accepts only plain `SHOW` targets. It walks the whole tree for write nodes and refuses functions that change state or run SQL from a string (`query`, `checkpoint`, `json_execute_serialized_sql`, `enable_*`, `disable_*` and others), and the functions that send SQL to an attached database, such as `postgres_query`, `postgres_execute`, `mysql_query`, `mysql_execute` and `sqlite_query`. Anything it can't parse is refused. The error is `query_not_read_only` and points to `data_create_table`.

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

Notebook cells define their views in the read-write instance too, through `Database.write(external_access=False)`. That connection gets the same `allowed_paths`, `enable_external_access = false` and `lock_configuration = true` as the read-only instance, so it can change the database but can't touch files.

## Jobs

Every query is a job in `JobRunner`: an id (`job_` plus 12 hex characters), a status (`queued`, `running`, `done`, `failed`, `cancelled`), elapsed time and a result. Four run at once. The runner keeps the last 200 finished jobs in memory, so ids last until the server restarts.

`data_query` starts the job and waits up to `wait_seconds` (10 by default, 60 at most). A query that finishes in time returns its first page. One that doesn't returns `status: "running"` and the job id.

Cancel calls DuckDB's `interrupt()` on the query's cursor, and the result writer checks for a cancel between batches. In the tests a cancelled query stops in well under a second and its history entry says `cancelled`.

## Results

A finished query streams from DuckDB's Arrow reader into `.stelle/cache/results/<id>.arrow`, an Arrow IPC file of zstd-compressed record batches of up to 65,536 rows. `<id>.json` beside it holds the columns with their DuckDB types, the total row count and the row where each batch starts.

`page(result_id, offset, limit)` memory-maps the file and reads only the batches the slice overlaps. `page_ipc` returns the slice as Arrow IPC stream bytes for the HTTP API. The slow test pages through a 5-million-row result and checks each page grows Arrow's memory by less than 50 MB.

A result file can't grow past `[data] max_result_mb` (8192). A query whose result passes it is stopped with `result_too_large`, and the error suggests a `LIMIT`, an aggregate or a higher setting. Notebook cell outputs have the same limit.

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

Excel files are read with python-calamine in a child process, so a damaged or hostile file can't take the server down with it. On Linux the child is capped at 4 GB of memory; macOS may refuse the cap and Windows has none. On every system it's stopped after 10 minutes. Either way the import fails with `unsupported_file` and suggests saving the sheet as CSV. Without a sheet, every sheet becomes its own source, named `<file>_<sheet>`. `header_row` picks the row with column names, and `header_rows` joins stacked header rows, filling merged cells across the columns they span. Each column's type comes from its cells: whole numbers become `BIGINT`, numbers `DOUBLE`, dates and datetimes their types, mixed columns text. The sheet is written to Parquet for DuckDB to read. A linked sheet keeps that Parquet in `.stelle/cache/sources/` and rebuilds it when the file changes.

Parquet uses `read_parquet`. JSON uses `read_json` with format detection, and NDJSON uses it with `format = 'newline_delimited'`.

### Databases

Postgres and MySQL attach through DuckDB's extensions, SQLite through DuckDB's sqlite extension. The password is resolved from the secret store at attach time and goes into a temporary DuckDB secret, so it never appears in an `ATTACH` string. Error messages pass through the redactor and have the password replaced before they leave the engine.

Databases attach `READ_ONLY` in both instances. A user can attach one writable from the UI or CLI (`read_only: false`), which affects only the read-write instance; MCP clients can't.

Attachments are made again every time an instance opens, since DuckDB keeps them per instance.

### Tables from queries

`data_create_table` runs `CREATE TABLE <name> AS <sql>` in the read-write instance and records the SQL in `sources.yaml`. The SQL has to pass guard 1, and DuckDB's own parser has to find exactly one `SELECT` statement in it. The connection has file access switched off, so the query can read workspace tables but not files or URLs. The same checks run when a table source is rebuilt from `sources.yaml`. Names can't clash with an existing source or table; replacing one means removing it first, which is destructive and always needs approval.

## Schema

`data_schema` returns every source with its tables, and each table with its columns, types and row count. Row counts come from the same place as `data_list_sources`. Tables in the workspace database that no source owns are listed under `other_tables`.

## Profiles

`data_profile_table` profiles one table or view, qualified for attached databases. It runs as a job in the read-only instance, like a query: it waits up to `wait_seconds` (30 by default) and otherwise returns `status: "running"` with a job id. `data_cancel_job` stops it. Calling `data_profile_table` again while a profile of the same table is running returns that job.

### What it computes

`SUMMARIZE` gives each column's type, min, max, approximate distinct count, mean, standard deviation and quartiles. Then, per column:

- exact null counts, and exact distinct counts up to 1,000,000 profiled rows. Above that the distinct count is DuckDB's HyperLogLog estimate and `distinct_approximate` is true;
- the 10 most common non-null values with their counts;
- for number and date columns, a histogram of 20 equal-width bins. Date bins work on epoch seconds and come back as ISO dates or timestamps;
- for number columns, the values outside 1.5 times the interquartile range. Number statistics leave out infinity and NaN.

Each column gets a `category`: `number`, `date`, `text`, `boolean` or `other`. Values longer than 200 characters are cut.

### Flags

Each flag has a code and a one-line reason.

| Code | When |
| --- | --- |
| `mostly_null` | Over 90% of values are null |
| `single_value` | Every non-null value is the same |
| `numbers_as_text` | Text where 90% or more of the non-blank values parse as numbers |
| `dates_as_text` | Text where 90% or more of the non-blank values parse as dates or timestamps |
| `outliers` | Any values outside 1.5 times the interquartile range; the reason gives the count and the fences |
| `looks_like_id` | Text with at least 20 values, 95% or more of them distinct, none with whitespace and none over 64 characters |

### Sampling

Tables with more than `[data] sample_above` rows (10,000,000 by default) are profiled on a random sample of about `[data] sample_rows` rows (1,000,000 by default). A call can pass its own `sample_above` and `sample_rows`. The background profile after an import uses the settings, so it shares its cache entry and its running job with a profile the UI asks for.

The sample is Bernoulli with a fixed seed: each row is kept with probability `sample_rows / rows`, so the size is close to `sample_rows` but not exact, and the same table gives the same sample. It is copied once into a temporary table on the job's cursor, profiled there and dropped afterwards. The profile says `sampled: true`, gives `row_count` and `profiled_rows`, and the note says how big the sample was.

This was measured against the old reservoir sample and against `USING SAMPLE` in every profile query; the timings are in `docs/decisions.md` under STL-08.

### Cache

Profiles are kept in `.stelle/cache/profiles/`, one JSON file per table. A cached profile is used when the source's fingerprint, the profile version and the sampling settings all match. A linked file's fingerprint is its size and modification time. Anything else's is its row count and a hash of its column names and types.

`refresh: true` profiles again. `data_remove_source` deletes the cached profile with the source.

### After an import

When `data_import_file` succeeds, a profile of each new source starts in the background. Its job id is `profile_job_id` in the import's result. If the profile fails, the import still stands and the failure is the job's error, which `data_job_status` shows.

### Output

```json
{
  "status": "done",
  "job_id": "job_4beef931edbe",
  "from_cache": false,
  "note": null,
  "profile": {
    "table": "transactions",
    "row_count": 50000,
    "profiled_rows": 50000,
    "sampled": false,
    "fingerprint": "file:797466:1796230485921368753",
    "created_at": "2026-12-02T14:03:11.402918Z",
    "elapsed_seconds": 0.21,
    "columns": [
      {
        "name": "amount",
        "type": "DECIMAL(12,2)",
        "category": "number",
        "null_count": 0,
        "null_rate": 0.0,
        "distinct_count": 20490,
        "distinct_approximate": false,
        "min": 1.0,
        "max": 9952.0,
        "mean": 163.3989718,
        "std": 630.4561571944417,
        "quartiles": [5.37, 28.1, 143.76],
        "top_values": [{"value": 1000.0, "count": 186}, {"value": 100.0, "count": 161}],
        "histogram": [{"start": 1.0, "end": 498.55, "count": 46978}],
        "outliers": 5771,
        "flags": [
          {
            "code": "outliers",
            "reason": "5,771 values (11.5%) are outside 1.5 times the interquartile range, below -202.21 or above 351.34."
          }
        ]
      }
    ]
  }
}
```

The example shows two of the ten top values and one of the twenty bins. Each bin's `start` is inclusive and its `end` exclusive, except the last bin's.

## Explain

`data_explain_sql` parses SQL with sqlglot in DuckDB's dialect and returns its parts. It never runs anything: `DROP TABLE x` comes back explained and the table is still there. Only the first statement is explained; a second one adds a warning.

### Limits

Explain refuses statements that are too big to explain in reasonable time, with `explain_too_complex` and a message saying which limit it hit. The limits are `[data]` settings:

| Setting | Default | What it limits |
| --- | --- | --- |
| `explain_max_chars` | 100,000 | Length of the SQL, in characters |
| `explain_max_depth` | 500 | Depth of the syntax tree. A chain of 600 `OR`s is about 600 deep |
| `explain_max_items` | 10,000 | Nodes in the syntax tree. Each name, value and operator is one |
| `explain_timeout_seconds` | 10 | How long explain may run |

Brackets or function calls nested about 15 deep hit Python's recursion limit in the parser and also give `explain_too_complex`.

Explain runs on one of two worker threads, so a slow one doesn't hold up the server's other requests. The caller stops waiting at the time limit. Explain's own loops check the same deadline and stop soon after; sqlglot's `qualify` step can't be stopped part way, which is what the input limits are for.

### Positions

sqlglot records positions on identifiers and literals only. Stelle parses with a subclass of DuckDB's parser that also records, for every node a `_parse_*` method returns, the characters that method consumed. A node's span is that range joined with its children's, trimmed of parentheses that wrap the whole thing, and widened until its brackets balance, so `count(*` becomes `count(*)`.

Every item has `start` and `end` offsets into the original SQL and the `text` between them: `sql[start:end] == text`. They count Unicode code points, as Python does, so the web UI converts them to UTF-16 positions for the editor. In a result capped for an MCP client they are null.

### Names

The engine reads the catalog from the read-only instance: every table and view with its columns, and the source each belongs to. Explain qualifies a copy of the statement against it with sqlglot's `qualify`, which also expands `*` and `EXCLUDE`. Items read their text and position from the original tree and their meaning from the qualified copy. Output columns get their input columns from sqlglot's lineage, through CTEs and subqueries.

Unknown tables, unknown columns and references to tables the query doesn't read are warnings, each with a position. SQL that doesn't parse returns `ok: false` and an `error` with the parser's message, line, column and position.

### Output

`statement` has the statement `type` (`select`, `insert`, `update`, `delete`, `create_table`, `create_view`, `drop`, `describe` and so on), a sentence, the `target` it creates, changes or drops, and the `query` inside it. A query breakdown has these lists of items:

| Field | Items |
| --- | --- |
| `ctes` | Each CTE, with its own breakdown in `query` |
| `tables` | Tables, views, CTEs, files and table functions read, with alias, the catalog name, the source and its kind, and the columns read from each |
| `columns` | Each column read, with its table and every reference |
| `joins` | Type (inner, left, right, full, cross, semi, anti, asof, positional or natural), the tables on the left, the table joined, the condition or `USING` columns, and the `=` keys |
| `filters` | `WHERE` split on top-level `AND`, then `HAVING`, then `QUALIFY`, each with its clause |
| `group_by` | Each grouping expression; `GROUP BY ALL` lists what it groups by |
| `aggregates`, `windows` | Each function, with arguments, and for windows the partition, order and frame |
| `order_by`, `limit`, `offset` | Sort keys with direction, and the limit and offset |
| `set_operations`, `branches` | The operators of a `UNION`, `INTERSECT` or `EXCEPT` and the queries they combine |
| `subqueries` | Where each sits, whether it's scalar, `EXISTS`, `IN` or a table, whether it's correlated, and its breakdown |
| `outputs` | Each output column with its expression and input columns |

For `SELECT country, sum(amount) AS total FROM transactions WHERE amount > 1000 GROUP BY country` the filter and the second output are:

```json
{
  "start": 61, "end": 74, "text": "amount > 1000",
  "sentence": "Keeps rows where `amount` is over 1000.",
  "clause": "where"
}
```

```json
{
  "start": 16, "end": 36, "text": "sum(amount) AS total",
  "sentence": "Returns `total`, worked out as `sum(amount)` for each group.",
  "name": "total", "expression": "sum(amount)", "sources": ["transactions.amount"]
}
```

Sentences come from templates, one per kind of item, with the SQL's own names in backticks. Comparisons, `BETWEEN`, `IN`, `LIKE`, `IS NULL`, `EXISTS` and `OR` of those get their own wording; anything else reads as "Keeps rows where `<expression>` is true."

## Formatting

`data_format_sql` pretty-prints with sqlglot's DuckDB generator, writing `x IS NOT NULL`, `NOT IN` and `NOT BETWEEN` where sqlglot would put `NOT` in front. sqlglot may move a comment or turn `--` into `/* */`. The SQL comes back unchanged with a note when it doesn't parse, when the formatted SQL is missing a comment, or when it doesn't parse back to the same statement.

## Paths

Every path an action takes, and every path in `sources.yaml`, has to resolve, after following symlinks, inside the workspace or a folder in `[data] allowed_folders`. Paths inside `.stelle/` are refused, whatever their case. Exports never overwrite a file.

Some paths are refused before anything touches them:

- network and device paths, such as `\\server\share\file.csv`, `//server/share/file.csv` and `\\?\C:\file.csv`. On Windows, even looking one up can send your login to the server it names;
- Windows paths relative to a drive's current folder, such as `C:data.csv`.

## Extensions offline

DuckDB downloads the `postgres`, `mysql` and `sqlite` extensions from `extensions.duckdb.org` the first time `data_attach_database` needs one, into `~/.duckdb/extensions`. After that they load from disk, so attaching works offline. Without the extension and without a connection, the attach fails with `attach_failed` and says to connect once. Reopening a workspace only loads extensions, never downloads them.

## Tests

`tests/data/` covers each module, the guards, every action through the dispatcher, and the fixture generators.

- The default run uses the 50,000-row transactions fixture and small files, and takes under a minute.
- `tests/data/explain_corpus/` holds 35 statements, each with a reviewed snapshot of its `ExplainOut`. A test checks every item's span against the SQL. After a deliberate change, rewrite the snapshots with `STELLE_UPDATE_SNAPSHOTS=1 uv run pytest tests/data/test_explain.py` and review the diff.
- `uv run pytest -m slow` runs the 5-million-row test with `memory_limit = 512MB`, and the sampling comparison at 20 million rows (about two minutes). Neither runs in CI.
- `uv run pytest -m db` runs the Postgres and MySQL tests against `docker-compose.test.yml`. They skip when the databases or extensions aren't there.

## Fixtures

`scripts/fixtures/` generates the test data with a fixed seed; the same seed gives byte-identical files. `scripts/make_fixtures.py` builds them from the command line:

```
uv run python scripts/make_fixtures.py transactions --rows 5000000 --out data/tx.parquet
uv run python scripts/make_fixtures.py game-events --out data/game_events.parquet
uv run python scripts/make_fixtures.py messy --out data/messy
uv run python scripts/make_fixtures.py big-parquet --out data/big.parquet
```

`transactions` and `game_events` are built in DuckDB from hashes of the row number and seed, on one thread so row groups come out the same every time. Each block of 1,000 transactions plants a burst, round amounts, shared devices and rapid in-and-out transfers, labelled in `planted_pattern`. All bursts fall in the week of 2 to 9 March and round amounts are 100, 500 or 1,000, so a profile shows both: the burst week is the busiest bin of the `ts` histogram and the round amounts are the top values of `amount`. `big-parquet` writes uncompressed transactions until the file passes 4.3 GB.
