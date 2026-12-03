# STL-15 — Chart templates and gallery

Issue: #23

> **Chart templates for the data workbench: the template format, matching to columns, the gallery in notebooks, saving your own, MCP tools, and the first 15 templates. Charts that need libraries beyond Vega-Lite are STL-16.**

**Model:** Fable 5.2

## 1. Goal

From any notebook result, someone picks a chart from a gallery that only shows charts that fit the data, with the columns already filled in, and gets a chart made for the question they're asking: anomaly bands, round-number spikes, a waterfall, a funnel. Claude can do the same through MCP. Adding a template later is one file and its test.

## 2. Context

Read first: `CLAUDE.md`, `docs/design.md`, `docs/architecture/notebooks.md` (especially Charts), `docs/architecture/data-engine.md`, and the STL-07 and STL-08 entries in `docs/decisions.md`. Charts today are `vega-lite` cells with a `data=` attribute, drawn with vega-embed through Vega's interpreter and a loader that loads nothing. `ChartForm.tsx` writes six kinds of spec. Load the frontend-design skill in `.claude/skills/frontend-design` before the UI work.

STL-11 and STL-12 run at the same time but only touch `src/stelle/api/`. Nothing here should touch it.

## 3. Scope

**Touch:** a new `src/stelle/data/charts/` package (template models, loading, matching, applying, actions), the built-in templates under it, the notebook view and chart form in `ui/apps/stelle/src/views/notebooks/`, chart helpers in `ui/packages/ui` if they're reusable, `tests/data/charts/`, the UI tests, docs in section 6.

### Template format

- One file per template. Keep it data, not code: an id, name, group, a one-line description of the question it answers, slots, an optional SQL prep step, the Vega-Lite spec, and notes.
- **Slots** name what the chart needs, each with a kind: `temporal`, `quantitative`, `nominal`, `ordinal` or `id`, whether it's required, and a hint for matching (for example "looks like an amount", "looks like an account id"). The spec refers to slots, never to real column names.
- **SQL prep** (optional): a SQL template using the same slots that aggregates in DuckDB before charting. Applying a template with one adds a SQL cell before the chart cell. Use it whenever charting the raw rows in the browser would mislead, because the UI only draws the first 5,000 rows. Prep SQL goes through the same read-only guard as any query.
- A template can expose a few **options** (window size, threshold, top N, bin size) with defaults and bounds.
- Validate every template against a Pydantic model on load. A bad user template is skipped with a clear error, not a crash.
- Templates use the theme's colours and fonts from `ui/packages/ui`, not their own, so they look right in light and dark.

### Matching

- Given a cell's result columns and types, return the templates that fit, ranked, each with its best guess for every slot and a short reason ("amount: `txn_amount`, numeric and named like money").
- Matching is deterministic code: column types, names and simple stats from the profiler where they're cached. No AI.
- A template that can't fill a required slot isn't shown, except under "Show all", where it says which slot is missing.

### Built-in templates (first 15)

All plain Vega-Lite, each with SQL prep where it needs it.

- **Fraud and AML:** time series with anomaly bands (rolling mean and standard deviation, points outside marked); amount distribution with round-number spikes highlighted; activity heatmap by hour and weekday; transaction velocity per account (top N accounts by count in a window).
- **Product and games:** conversion funnel; DAU and MAU with the stickiness ratio; A/B result with confidence intervals; economy sources against sinks.
- **Finance:** waterfall; candlestick; running balance; period over period comparison.
- **General:** small multiples; scatter with a trend line; stacked area.

Each template gets a fixture dataset in `tests/data/charts/fixtures/` shaped like real data for its use, made by a script with a fixed seed, not copied from anywhere.

### Saving your own

- From any chart cell, "Save as template": pick which columns become slots and their kinds, name it, choose a group.
- Saved to the workspace in `charts/templates/`, or to the user's config folder so every workspace sees it. The second is `ui` and `cli` only.
- User templates show beside the built-in ones, marked as yours.

### Gallery UI

- Opens from a result or a chart cell. Groups as tabs or a side list, a search box, and a small live preview of each fitting template drawn from the actual data (first rows only, drawn lazily as they scroll into view).
- Picking a template shows the slot mapping, editable with column pickers, and the options. Apply adds the cells to the notebook.
- The existing chart form stays for quick charts. Make the gallery feel like part of the same app: `docs/design.md`, `ui/packages/ui` only, keyboard-usable, and fine at 1280 px wide.

### MCP actions

| Action | Class |
| --- | --- |
| `data_list_chart_templates` (all, or ranked for a given cell with slot guesses) | read |
| `data_apply_chart_template` (adds the prep and chart cells to a notebook; the approval shows the cells) | write |
| `data_save_chart_template` (to the workspace only) | write |

- Reuse how `data_propose_cell` makes and shows its approval.
- Docstrings written for Claude: when to pick a template over writing a spec, what the slots mean, what the approval shows.

### CLI

`stelle data charts list [--for <notebook>#<cell>]`.

**Don't touch:** `src/stelle/api/`, the dispatcher, approvals and audit modules except to reuse them, the notebook file format (a template's output is ordinary SQL and `vega-lite` cells), `ci.yml`.

**Dependencies:** none expected. Everything here is Vega-Lite.

## 4. Acceptance criteria

- All 15 templates load, validate, and render without Vega errors or warnings against their fixtures. Do this in Vitest by compiling and rendering to SVG in Node, so it runs in CI cheaply.
- Each template is matched to its own fixture with every slot guessed right, and isn't offered for a dataset it can't fit.
- Applying a template writes cells that open, run and draw in an ordinary notebook, and the file still round-trips byte for byte.
- A saved template applies to a different table with the same shape.
- From `mcp:test`: listing runs; applying and saving ask, and the approval shows the cells or the template.
- Playwright, in the E2E workflow only: open the gallery on a fixture, apply three templates, and take screenshots of the gallery and of every template in light and dark. Look at them before opening the PR.
- `uv run poe check` passes and `ci.yml` stays under 5 minutes.

## 5. Tests

Template model validation, matching (including near misses and "Show all"), SQL prep through the guard, applying into a notebook, saving to both places, dispatcher tests for the three actions from each actor, the Vitest render test for every template, gallery component tests, the CLI, and the Playwright flow.

## 6. Finish by

Open a PR titled `STL-15: Chart templates and gallery` starting with `Closes #<this issue>`, and **don't merge it**. Log decisions in `docs/decisions.md` under STL-15 (template format, matching rules, where user templates live), add `docs/architecture/chart-templates.md` with a short "how to add a template" section, update the Charts section of `docs/architecture/notebooks.md`, set STL-15 to Done in `docs/roadmap.md`, and save this brief as `docs/handoffs/STL-15.md`. Run humanizer on the new docs.


---
_Generated by [Claude Code](https://claude.ai/code)_
