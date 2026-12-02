# STL-07 — Notebooks and charts

Issue: #15

> **Notebooks and charts, back end and UI. The last feature task of data workbench stage 1; STL-09 hardens and releases.**

**Model:** Fable 5.2

## 1. Goal

Work in Stelle can be kept, rerun and shared as notebooks: plain Markdown files mixing prose, SQL cells, Python cells and charts, readable on GitHub and clean in a git diff. SQL cells rerun when what they depend on changes. Claude can read notebooks and propose cells, with every change approved.

## 2. Context

Read first: `CLAUDE.md`, `docs/brief-data-stage1.md` (Notebooks, Charts, MCP tools), `docs/architecture/data-engine.md`, `docs/architecture/security.md`, `docs/design.md`, `docs/decisions.md`, and the vendored skills in `.claude/skills/`.

## 3. Scope

**Touch:** `src/stelle/data/` (new `notebooks/` package), `src/stelle/server/` if routes are needed, `ui/`, tests, `.github/workflows/e2e.yml` (extend Playwright), docs in section 6.

### File format

- A notebook is `notebooks/<name>.md`. Cells are fenced code blocks with attributes, for example ```` ```sql {#monthly_revenue} ````. Languages: `sql`, `python`, `vega-lite`. Prose between cells is ordinary Markdown.
- A chart is a `vega-lite` block whose spec names its data cell, for example `{#revenue_chart data=monthly_revenue}`.
- Outputs are never stored in the file. They're cached under `.stelle/cache/notebooks/` and keyed on the cell's source and its inputs.
- **Round trip is the hard requirement:** open and save without edits gives a byte-identical file, including line endings, blank lines, prose, unknown fence languages and attributes you don't recognise. Editing one cell changes only that cell's lines. Property-based tests (Hypothesis, MPL-2.0) generate notebooks and check this.
- Cell ids are optional for prose-only use but required for a cell to be referenced. The UI assigns readable ids (`cell_1`) when you add a cell, editable.

### Execution

- **SQL cells** run through the data engine. A cell with an id becomes a view named after the id, scoped to its notebook (one DuckDB schema per notebook, put on the search path while it runs) so two notebooks can both have `monthly_revenue`.
- **Dependencies** come from sqlglot's table references. When a SQL cell changes or reruns, the cells that read from it rerun in order. Cycles and references to unknown cells are errors shown on the cell. Show each cell's state: fresh, stale, running, error.
- **Python cells** run in a separate kernel process per notebook, started on first use and stopped when the notebook closes or the server stops. In the kernel, `stelle.sql("...")` returns a pandas or Polars frame from a read-only query, and `stelle.cell("monthly_revenue")` returns a cell's result. A cell's last expression, if it's a DataFrame, becomes its output table; printed text is captured. Python cells rerun only when you run them, and show as stale when an input cell changed.
- A long-running cell can be cancelled. A crashed kernel shows an error and restarts on the next run.

### Charts

- Line, bar, scatter, histogram, heatmap and box plot, built from a cell's result with a small form: x, y, colour, aggregation, and title. The form writes a Vega-Lite spec into the notebook; you can also edit the spec by hand.
- Rendered with vega-embed in the UI, styled from the design tokens in light and dark. Export as PNG or SVG.

### UI

- Notebooks in the left navigation: list, create, rename, delete (with confirmation).
- Notebook view: prose cells render as Markdown and edit in place; code cells use the existing SQL editor (and CodeMirror's Python mode); each cell has run, state, and its result in the existing grid with paging; charts render under their spec.
- Run all, run from here, and Ctrl/Cmd+Enter in a cell. Dependency links visible on each cell (what it reads, what reads it).
- Save writes the file; unsaved changes are marked. External changes to the file (from git or another editor) are picked up when there are no unsaved edits, otherwise you're asked which to keep.

### MCP and approvals

| Action | Class |
| --- | --- |
| `data_list_notebooks`, `data_read_notebook` (cells with ids, languages, sources and cached output summaries) | read |
| `data_propose_cell` (add or change one cell; the approval shows a diff of the file) | write |
| `data_run_notebook_cell` for SQL cells | write |
| Running a Python cell from MCP | destructive: always asks, because it runs arbitrary code |

The approval screen shows proposed cell changes as a diff.

**Don't touch:** the dispatcher, approvals, audit and secrets modules in `core/`, `src/stelle/mcp/`, `ci.yml`.

**Dependencies:** likely `pandas` or `polars` in the `data` extra, Hypothesis (dev), vega, vega-lite and vega-embed (BSD-3-Clause), CodeMirror's Python language package, a Markdown renderer for prose. Check each licence on its own page. If server-side image export needs something like vl-convert, check its licence and size first and say so in the PR.

## 4. Acceptance criteria

- Round-trip property tests pass, plus fixed cases: Windows line endings, no trailing newline, nested fences, prose only, unknown languages.
- A demo notebook in `examples/demo/notebooks/` on the `transactions` fixture (monthly totals, the burst week, top customers, a chart) runs from top to bottom, and editing the first SQL cell reruns only the cells below that depend on it.
- A cycle between two cells is reported on both cells and runs nothing.
- A Python cell reading `stelle.cell(...)` gets the right frame; cancelling a `time.sleep(60)` cell stops it within a second; killing the kernel process shows an error and the next run works.
- From Claude Code: list and read notebooks, propose a cell (appears in Approvals with a diff; approving writes it), run a SQL cell after approval. A Python run always asks, even with the `write` allowance on.
- Two notebooks with a cell called `monthly_revenue` don't collide.
- Chart export to PNG and SVG works in light and dark.
- Playwright extended: open the demo notebook, run all, change a cell, see dependants rerun, build a bar chart with the form. Passes in the manual E2E workflow.
- Screenshots of the notebook view and a chart, light and dark, in `docs/screenshots/stl-07/` and in the PR.
- `uv run poe check` passes and `ci.yml` stays under 5 minutes.

## 5. Tests

Parser and writer unit and property tests, dependency graph tests, execution tests for SQL and Python cells, kernel lifecycle tests, action tests through the dispatcher including `mcp:test`, Vitest for the notebook UI, and the Playwright flow.

## 6. Finish by

Open a PR titled `STL-07: notebooks and charts` starting with `Closes #<this issue>`, and **don't merge it**. Update `docs/roadmap.md`, log decisions in `docs/decisions.md` under STL-07, add `docs/architecture/notebooks.md` (file format, execution model, kernel isolation), update `docs/architecture/security.md` with what Python cells can and can't reach, and save this brief as `docs/handoffs/STL-07.md`. Run humanizer on all new prose, including UI text.
