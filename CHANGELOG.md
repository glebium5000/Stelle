# Changelog

Each release lists what changed for people who use Stelle. Task IDs match the GitHub issues.

## [0.1.0]

The first release: the data workbench, stage 1. The API client and PDF toolkit aren't in it.

### Data workbench

- Add CSV, TSV, Excel, Parquet and JSON files as sources, linked or imported. Messy files load or give an error that names the row and the reason.
- Attach SQLite, Postgres and MySQL databases, read-only by default. Passwords are `secret:<name>` references, kept in the OS keychain, environment variables or an encrypted file.
- Query everything in DuckDB SQL from the editor, with autocomplete, formatting and Ctrl+Enter to run. Only statements that read data run; writes and DDL are refused.
- Scroll results of any size. The grid holds at most three pages in memory.
- Profile a table: types, nulls, distinct counts, ranges, histograms, top values, and flags that say why a column looks odd.
- Explain a query: its tables, joins, filters, grouping and output columns, each linked to the SQL it came from.
- Query history, export to CSV, Parquet or Excel, and saving a result as a table.

### Notebooks

- Notebooks are Markdown files with SQL, Python and Vega-Lite cells. They round-trip byte for byte, and outputs are never written into them.
- Running a SQL cell reruns the SQL cells that read it. Python cells run on request, one Python process per notebook.
- Charts built with a form or written by hand, exported as PNG or SVG.
- Unsaved edits are kept as drafts and offered back after a restart.

### Claude Code and other MCP clients

- `stelle mcp` gives an MCP client the data tools: sources, queries, profiles, explain, notebooks and proposed cells.
- Reads run straight away. Writes and network calls wait for your approval, unless you allow them for the session. Destructive actions, Python, and network calls that send a secret always wait.
- Approve or reject on the Approvals screen or with `stelle approvals`. Every MCP call is in a hash-chained audit log that `stelle audit verify` checks.

### Install

- A wheel with the web UI built in, for Linux, Windows and macOS, attached to the GitHub release.
