# Notebooks

`src/stelle/data/notebooks` reads and writes notebook files, works out which cell reads which, runs SQL and Python cells, caches what they produce and keeps each cell's state. A notebook is a Markdown file in `notebooks/` that mixes prose, SQL cells, Python cells and charts.

## Modules

| Module | What it holds |
| --- | --- |
| `document.py` | The file format: splitting a file into prose and cells, and edits that touch one cell |
| `graph.py` | Which cell reads which, the running order, cycles and other problems found by reading |
| `sql.py` | The DuckDB side: one schema per notebook, a view per cell, and running a cell's query |
| `cache.py` | Cell outputs under `.stelle/cache/notebooks/` |
| `kernel.py`, `kernel_child.py` | The Python process each notebook gets, and the server's end of it |
| `runtime.py` | `NotebookManager` for a workspace and `NotebookSession` for one open notebook |
| `actions.py`, `models.py` | The six notebook actions and their inputs and outputs |

`server/notebook_routes.py` holds the routes the web UI uses for the open copy of a notebook.

Chart templates are in `src/stelle/data/charts`, with their own page: [Chart templates](chart-templates.md).

## File format

A cell is a fenced code block whose language is `sql`, `python` or `vega-lite`. Its id and other attributes go in braces after the language:

````
# Card payments

The first cell picks the card payments.

```sql {#card_payments}
select txn_id, ts, amount from transactions where channel = 'card'
```

```vega-lite {#by_month data=monthly_totals}
{"mark": "bar", "encoding": {"x": {"field": "month", "type": "temporal"}}}
```
````

- `#name` is the cell's id. Other cells read the cell by it. An id is up to 63 letters, digits and underscores, starting with a letter or an underscore, so SQL and Python can both use it unquoted. Ids compare without case, as SQL names do. A cell without an id runs, but nothing can read it.
- `data=name` on a `vega-lite` cell names the cell whose result the chart draws.
- Everything else is prose: Markdown, fenced blocks in other languages, blocks with no language. Prose is whatever sits between two cells, so text added next to existing prose joins it.
- Outputs are never in the file.

GitHub highlights the first word after the fence, so `sql` and `python` cells read as code there and `vega-lite` cells as plain blocks.

### What counts as a fence

The parser follows CommonMark for fences at the top level: up to three spaces of indentation, three or more backticks or tildes, and a closing fence of the same character at least as long. So a four-backtick block that shows a `sql` fence as an example is prose, and so is a `sql` fence inside a tilde block. A fence that is never closed runs to the end of the file. Line endings are `\n`, `\r\n` or `\r`.

Fences inside block quotes and inside list items indented four or more spaces are left as prose.

### Round trip

A file is split into segments, and each segment keeps the exact text it was read from. Joining the segments gives the file back byte for byte: line endings, blank lines, indentation, spacing on the fence line, attributes Stelle doesn't know, a byte order mark, and bytes that aren't valid UTF-8.

An edit rebuilds one segment and leaves the others alone:

- New source is written with the cell's own line ending and the fence's indentation. If a line of the new code would close the fence, the fence gets longer.
- A new id or `data=` rewrites the fence line and keeps the other attributes where they were.
- A new cell is set apart by one blank line on each side. If the file had no final newline, the last line gains one.
- Deleting a cell removes its lines and one of the blank lines around it.
- Editing prose keeps the blank lines before and after it.

`tests/data/notebooks/test_document.py` checks this with Hypothesis: any bytes round-trip, generated notebooks give back the cells that went in, and an edit to one cell changes no other segment. Fixed cases cover Windows line endings, no trailing newline, nested fences, prose only and unknown languages.

## Which cell reads which

`graph.py` works on the text alone and runs nothing.

- A SQL cell reads the cells its table names match. The names come from sqlglot's scopes, so a CTE with a cell's name isn't a read. `nb_demo.monthly` counts as the cell too. `main.transactions` never does, which is how a cell reaches a table that a cell with the same name hides.
- A Python cell reads the cells named in `stelle.cell("name")`, and the SQL cells named in `stelle.sql("...")`, when the argument is a literal. Reads made with a computed name are picked up when the cell runs.
- A chart reads the cell in its `data=` attribute.

These problems show on the cell as an error and stop it from running:

| Code | When |
| --- | --- |
| `cell_cycle` | Cells read from each other in a loop, or a cell reads itself. Every cell in the loop gets it |
| `unknown_cell` | A SQL cell reads a plain name that is neither a cell nor a table in the workspace, or `stelle.cell` or `data=` names a cell that isn't there |
| `wrong_cell_kind` | A SQL cell reads a Python cell or a chart, or something reads a chart |
| `duplicate_cell_id`, `invalid_cell_id` | Two cells share an id, or an id isn't a usable name |
| `invalid_chart` | A chart's spec isn't a JSON object |
| `blocked` | The cell reads one that has any of the problems above |

The table names for `unknown_cell` come from DuckDB's own catalog, including its system views. Qualified names and anything that isn't a plain name, such as `'data/file.csv'`, are left for DuckDB to judge when the cell runs.

Cells run in an order where each comes after what it reads, and otherwise top to bottom.

## SQL cells

Each notebook has one DuckDB schema in the workspace database: `nb_demo` for `demo.md`. A name that isn't already lower-case letters, digits and underscores gets a short hash on the end (`Q3 report` becomes `nb_q3_report_` and eight hex digits), so two notebooks never share a schema.

A SQL cell with an id is a view in that schema, named after the id. While a cell runs, the schema is first on the search path, so cells read each other by bare name and two notebooks can both have `monthly_revenue`. From anywhere else, including `data_query`, the view is `nb_demo.monthly_revenue`.

Running a cell has two steps:

1. The views for the cell and for every SQL cell it reads are created or replaced, in order, in the read-write instance. Each view carries a hash of its cell's source and inputs as its comment, so views that are already right are left alone and nothing is written when all of them are. Views of cells that are gone are dropped.
2. The cell's own statement runs in the read-only instance, exactly like `data_query`, and its rows stream to the cache.

A cell holds one read-only statement. The same parse guard as `data_query` checks it, and so does DuckDB's parser, which has to see one `SELECT`. Defining a view is the only time a cell's text reaches the read-write instance, and that connection is opened with file access off: it can read the files linked sources point at and nothing else, and can't write files, attach or load anything. `EXPLAIN` runs but has nothing a view can hold, so other cells can't read it. `DESCRIBE` and `SUMMARIZE` do become views.

Defining a view takes the database's write lock, like any other write. It waits for running queries, up to 30 seconds, then fails with `database_busy`.

### Reruns

A run covers the cells you asked for and every SQL cell that reads them, directly or through other cells. Python cells never run because something they read did.

- Run on a cell, or Ctrl+Enter in it, runs that cell and the SQL cells that read it.
- Run from here, in the cell's menu, runs the cell and every cell below it.
- Run all runs every SQL and Python cell.

Editing a cell marks it and everything downstream stale straight away. They run when you run the edited cell.

If a cell fails, the cells that read it are skipped and stay stale. Cancel stops the running cell and drops what was queued behind it.

## Outputs and states

Outputs live in `.stelle/cache/notebooks/<schema>/`. Each is `<key>.json`, plus `<key>.arrow` when the cell produced a table, in the same Arrow format as query results. The key is a hash of the cell's language, id and source and of the keys of everything it reads. Change a cell or anything upstream of it and the key changes, so an old output can't be taken for a current one. Put the old source back and the old output is found again without running anything.

Each output also records a run id and, for every cell it read, that cell's key and run id at the time. A cell's state is worked out from these each time it's asked for:

| State | When |
| --- | --- |
| fresh | There's an output for the cell as it is, and nothing it read has run since |
| stale | There isn't, or something it read has changed or run again. The last output still shows, dimmed |
| running | It's running, or queued behind another cell |
| error | It has one of the problems above, or its last run failed |

A chart has the state of the cell it draws.

The cache keeps 200 outputs per notebook. Past that the oldest go, never those of current cells. Outputs survive a restart.

## Python cells

Each notebook gets its own Python process, started the first time one of its Python cells runs. It stops when you leave the notebook in the UI, when the notebook is renamed or deleted, and when the server stops. Cells share one namespace for as long as the process lives, so a later cell sees what an earlier one defined.

In a cell:

- `stelle.sql("...")` runs one read-only statement, with the notebook's cells readable by name, and returns a pandas DataFrame.
- `stelle.cell("monthly_revenue")` returns another cell's result. A SQL cell that isn't fresh runs first. A Python cell has to have run and ended with a DataFrame.
- Pass `frame="polars"` for a Polars frame if Polars is installed, or `frame="arrow"` for a pyarrow table. Decimals come back as floats in pandas, as DuckDB's own `.df()` gives them.
- If the last line is an expression that gives a pandas or Polars DataFrame, a Series or a pyarrow table, that becomes the cell's table. Any other value is shown as text, after whatever the cell printed. Printed output past 200,000 characters is cut.

`import stelle` in a cell gives the same `stelle`, with `sql` and `cell` on it.

Python cells run only when you run them. When a cell they read changes or runs again they show as stale. SQL cells can't read Python cells.

### How the process talks to the server

The kernel is `kernel_child.py`, started as a script with `-P` so its folder isn't on the import path. The workspace folder is. It never opens the workspace database. For `stelle.sql` and `stelle.cell` it sends a request up its stdout pipe. The server runs the query through the same read-only path as `data_query` and answers with the path of an Arrow file, which the kernel reads. A DataFrame going the other way is written to an Arrow file that the server reads through an in-memory DuckDB, so its column types read the same as a SQL cell's.

Messages are JSON lines. The kernel keeps the pipes for itself and points the usual stdin and stdout elsewhere, so nothing a cell or a library prints can break the protocol.

### Cancel and crashes

Cancel sends the kernel an interrupt for the run. On Linux and macOS that is a real `SIGINT` to the thread running the cell, so a sleep or a blocking read wakes up. On Windows the kernel raises `SIGINT` in its own process with `signal.raise_signal`, which also wakes a sleep in the cell. `_thread.interrupt_main()` doesn't, so it is only the fallback elsewhere. An interrupt that arrives before the cell's code has started stops it as it starts. A cell that hasn't stopped after three seconds takes the kernel with it, and the next run starts a new one.

If the process dies, the running cell shows `kernel_failed` with the exit code, its variables are gone, and the next run starts a new process. The kernel's stderr goes to `kernel.log` in the notebook's cache folder, and its last lines are shown with the error.

If the server dies, the kernel's stdin closes and it exits.

See [security.md](security.md) for what a Python cell can reach.

## Open notebooks

The server holds the open copy of a notebook: its text, with edits that aren't saved yet. Cells run from the open copy, so you don't have to save to run. Saving writes the file.

The web UI sends typing after a 400 ms pause and before any run or save. It checks the notebook every second and a half, and about three times a second while cells run.

A change to the file from outside, by git or another editor, is noticed on the next check. With nothing unsaved the file is read again, and cells that didn't change keep their place on the page. With unsaved edits nothing is lost: the UI asks whether to keep your edits or load the file, and Save is off until you pick.

An unedited notebook saves byte for byte. An edited one changes only the lines of the cells you edited.

### Drafts

Unsaved edits are also written to `.stelle/drafts/<name>.md`, each time an edit reaches the server, so they survive a server restart. A sidecar `<name>.json` holds when the draft was written, its SHA-256 and the SHA-256 of the file it started from. A draft whose text doesn't match its hash is ignored.

When the server opens a notebook that has a draft different from the file, the UI shows when the edits were made and asks whether to restore or discard them. It also says if the file has changed since. Typing before you choose doesn't overwrite the draft. Saving, Discard changes, discarding the draft and deleting the notebook remove it, and renaming moves it. MCP clients don't see drafts.

## Actions

MCP clients, the CLI and the web UI share these.

| Action | Class | Does |
| --- | --- | --- |
| `data_list_notebooks` | read | Notebooks with their size, cell count and whether the UI holds unsaved edits |
| `data_read_notebook` | read | Cells in order with id, source, state, what each reads, and a summary of its cached output |
| `data_propose_cell` | write | Adds or changes one SQL cell, chart or block of prose in the file |
| `data_propose_python_cell` | destructive | Adds or changes one Python cell in the file |
| `data_run_notebook_cell` | write | Runs one SQL cell and the SQL cells that read it |
| `data_run_python_cell` | destructive | Runs one Python cell |

For an MCP client, `data_read_notebook` gives each table's row count, columns and first five rows, cuts long sources and printed text, and stays under 20,000 characters. If the UI has unsaved edits it says so, and running is refused with `notebook_unsaved` until they're saved or discarded.

A proposal takes the cell's full new source. An id the notebook has changes that cell. A new id adds a cell, after the cell named in `after` or at the end. A notebook that doesn't exist is created. The result has the change as a unified diff and the file's SHA-256, which also goes in the audit log. If the notebook is open with nothing unsaved, the open copy picks the change up. If it has unsaved edits, you're asked which to keep.

Running from an MCP client is one cell at a time, by id. The run waits up to `wait_seconds` and otherwise returns `status: "running"`.

Python has its own two actions because an action has one class, and anything that puts Python into a notebook or runs it has to ask every time. `data_propose_cell` refuses Python cells and `data_run_notebook_cell` refuses to run them for MCP clients. That refusal comes when the action runs: without the write allowance, the request waits for approval first, the approvals screen says it names a Python cell, and approving it runs nothing. The web UI runs any cell through `data_run_notebook_cell`.

## Routes for the web UI

These take the UI and CLI tokens. The MCP token gets 403.

| Route | Does |
| --- | --- |
| `POST /api/data/notebooks` | Creates a notebook |
| `POST /api/data/notebooks/{name}/rename` | Renames the file and moves its cached outputs |
| `DELETE /api/data/notebooks/{name}` | Deletes the file, its outputs and its schema |
| `POST /api/data/notebooks/{name}/edit` | Applies edits to the open copy: set a cell's source, id or data cell, add a cell, delete one |
| `POST /api/data/notebooks/{name}/save` | Writes the open copy to the file |
| `POST /api/data/notebooks/{name}/resolve` | Settles a conflict: `mine` or `disk` |
| `POST /api/data/notebooks/{name}/discard` | Throws away unsaved edits and the draft and goes back to the file |
| `POST /api/data/notebooks/{name}/draft` | Restores or discards the draft found when the notebook was opened: `restore` or `discard` |
| `POST /api/data/notebooks/{name}/cancel` | Stops running cells |
| `POST /api/data/notebooks/{name}/close` | Stops the notebook's Python process. Unsaved edits are kept |
| `GET /api/data/notebooks/{name}/outputs/{key}/pages` | A slice of a cell's table as Arrow IPC |
| `POST /api/data/notebooks/proposal-diff` | What a waiting proposal would change, for the approvals screen. Writes nothing |

A notebook's name is its file name without `.md`: up to 80 characters, no slashes and nothing Windows refuses.

## Charts

A chart is a Vega-Lite spec in a `vega-lite` cell, with `data=` naming the cell it draws. There are three ways to get one:

- The form in the UI writes specs for six kinds: line, bar, scatter, histogram, heatmap and box plot, from x, y, colour, aggregation and title.
- The chart gallery offers the templates that fit a result's columns, with the columns filled in. Applying one adds the chart and, for most templates, a SQL cell before it that aggregates. [Chart templates](chart-templates.md) covers the format, the matching and the three chart template actions.
- You can write the spec by hand.

Any chart cell can be saved as a template of your own from its menu.

The UI draws charts with vega-embed from the first 5,000 rows of the data cell's output and says so when there are more. Aggregation in a spec happens in the browser on those rows, so aggregate in SQL to chart a larger result. Templates with a prep step do this for you. Dates and timestamps reach the chart as local time. PNG and SVG export come from the drawn chart, in the theme on screen.

Specs run through Vega's expression interpreter, not `eval`, and with a loader that loads nothing: a spec can't make the browser fetch data, images or links.

## Tests

- `test_document.py`: the format, with fixed cases and Hypothesis properties.
- `test_graph.py`: reads, order, cycles and the other problems.
- `test_sql_cells.py`: views, schemas, reruns, states, cancel and the cache.
- `test_python_cells.py`: reading cells, output, cancel within a second, a killed kernel, shutdown.
- `test_notebook_actions.py`: every action through the dispatcher as `ui` and `mcp:test`, with approvals and the write allowance.
- `test_demo_notebook.py`: `examples/demo/notebooks/demo.md` from top to bottom.
- `tests/server/test_notebook_routes.py`: each route with all three tokens.
- `ui/apps/stelle/e2e/notebooks.spec.ts`: the same flows in a browser. It runs in the manual E2E workflow.
