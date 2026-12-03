# Chart templates

`src/stelle/data/charts` holds chart templates: ready-made charts that each answer one question, matched to the columns of a notebook cell's result. Applying one adds ordinary cells to the notebook, a `vega-lite` cell and, for most templates, a SQL cell before it that does the sums.

## Modules

| Module | What it holds |
| --- | --- |
| `models.py` | The template format as Pydantic models, and the inputs and outputs of the actions and routes |
| `store.py` | Loading templates from the three places they live, and saving yours |
| `matching.py` | Which columns fit which slots, and the ranking |
| `render.py` | Filling a template's slots and options in: the spec and the prep SQL |
| `notebook.py` | Ranking for a cell, applying, previews, and turning a chart cell into a template |
| `actions.py` | The three actions |
| `templates/` | The built-in templates, one YAML file each |

`server/chart_routes.py` holds the routes the gallery and the approvals screen use.

## The template file

A template is one YAML file named after its id. This is a short one:

```yaml
id: daily_total
name: Daily total
group: general
question: How much came in each day, week or month?
slots:
  - name: time
    kind: temporal
    hint: looks like a date
    names: [date, day, ts, created_at]
  - name: amount
    kind: quantitative
    names: [amount, total, value]
  - name: category
    kind: nominal
    required: false
    names: [category, type]
options:
  - name: grain
    type: choice
    default: day
    choices: [day, week, month]
prep: |
  select date_trunc('{{grain}}', {{time}}) as period, {{category}} as category, sum({{amount}}) as total
  from {{source}}
  group by all
  order by period
spec:
  mark: bar
  encoding:
    x: {field: period, type: temporal, title: "{{time}}"}
    y: {field: total, type: quantitative, title: "{{amount}}"}
    color: {field: category, type: nominal, title: "{{category}}"}
```

| Field | What it is |
| --- | --- |
| `id` | Up to 40 lower-case letters, digits and underscores, starting with a letter. The file is `<id>.yaml` |
| `name`, `question` | What the gallery shows: the chart's name and the question it answers, in one line |
| `group` | `fraud`, `product`, `finance` or `general` |
| `slots` | One to twelve columns the chart needs. Each has a `name`, a `kind`, and optionally `required: false`, a `label`, a `hint`, `names` and `with_time` |
| `options` | Up to eight settings. An `integer` or `number` has a `default`, `min` and `max`. A `choice` has a `default` and `choices` |
| `prep` | One SELECT that reads `{{source}}`, the cell the chart is made from. Leave it out when the chart draws the rows as they are |
| `spec` | A Vega-Lite spec without `data` or `datasets` |
| `notes` | Anything the reader should know before using it. The gallery shows it beside the preview |

A slot's kind is `temporal`, `quantitative`, `nominal`, `ordinal` or `id`. `names` lists words a fitting column's name tends to hold, most telling first. `with_time` on a temporal slot means it needs a time of day, so a date column doesn't fit.

Unknown keys are refused, which catches a misspelt field.

### Placeholders

| Where | Written as | Becomes |
| --- | --- | --- |
| Spec | `{{slot}}` | The column's name as text, for titles |
| Spec | `{{slot\|field}}` | The column as a Vega-Lite field, with dots and brackets escaped |
| Spec | `{{slot\|datum}}` | The column as an expression reads it: `datum["name"]` |
| Spec | `{{option}}` | The option's value. A string that is only the placeholder becomes the number itself |
| Prep | `{{slot}}` | The quoted column, or `NULL` for an optional slot left empty |
| Prep | `{{option}}` | The option's value |
| Prep | `{{source}}` | The quoted id of the cell being charted |

When an optional slot is left empty, the part of the spec that names it is taken out: the string takes the object it sits in with it, so a colour channel, a layer or one tooltip goes. At the top level only that key goes. In the example above, leaving `category` empty removes the whole `color` channel.

Option values are checked against the option's bounds or choices before they reach the SQL, and a choice is only letters, digits and underscores.

### What loading checks

- The models: names, bounds, every placeholder names a slot or an option, every slot is used, the spec is under 60,000 characters and the prep under 20,000.
- The prep, with stand-in columns, goes through the same read-only guard as a SQL cell. This runs twice: with every slot filled and with only the required ones.
- With only the required slots filled, the spec still has a mark or a layer.
- The file's name matches the id, and the file is under 200 KB.

A broken built-in template is a bug, so it raises. A broken template of yours is skipped. The listing carries a `problems` list with the file's path and what is wrong, and the gallery and the CLI show it.

### Colours and fonts

A template names no colours or fonts. The chart component in `ui/packages/ui` gives every spec the theme's config: series take the six chart colours in order, a heatmap runs from `chart-low` to `chart-high`, and text and grid lines use the app's tokens. A template that wants a fixed order of colours sets the scale's `domain`, as the candlestick does with Up and Down.

## Where templates live

| Place | Origin | Who can save there |
| --- | --- | --- |
| `src/stelle/data/charts/templates/` | `builtin` | Nobody: they ship with Stelle |
| `charts/templates/` in the workspace | `workspace` | The web UI and MCP clients |
| `charts/templates/` in your config folder | `user` | The web UI |

The config folder is `STELLE_CONFIG_DIR` if set. Otherwise it's `%APPDATA%\Stelle` on Windows, `~/Library/Application Support/Stelle` on macOS, and `$XDG_CONFIG_HOME/stelle` or `~/.config/stelle` elsewhere. Templates there show in every workspace you open.

They load in that order. A file whose id is already taken is skipped and reported, so a file of yours can't replace a built-in template.

## Matching

`match()` in `matching.py` takes a template and a list of columns and returns a column for each slot, the reason for each, and a score. It reads types, names and cached distinct counts, and the same columns always give the same answer.

### Type

A column can fill a slot only if its type fits the slot's kind:

| Kind | Fits well | Fits |
| --- | --- | --- |
| temporal | date, timestamp | |
| quantitative | whole number, decimal | boolean |
| nominal | text, enum, boolean | whole number, UUID |
| ordinal | whole number, enum | text |
| id | text, UUID, whole number | |

Lists, structs and other types fit nothing.

### Names

The column's name is split into words (`txnAmount_USD` gives txn, amount, usd) and compared with the slot's `names`. A whole-name hit scores more than a hit on part of the name, and earlier entries in `names` win ties.

A column whose name ends in id, uuid, guid, key, ref, no, number or code scores higher for an id slot and lower for a quantitative, nominal or ordinal one, so `account_id` isn't taken for an amount. A whole number without such a name counts for less as an id.

### Distinct counts

If a table the cell reads has a cached profile, the distinct counts of columns with the same name and type nudge the score: few values suit a nominal slot, many suit an id. Nothing is profiled to find out.

### Assignment

Each column goes to one slot. The best-scoring pairs are taken first. If that leaves a required slot empty while another arrangement would fill it, columns are passed along until it is filled. An optional slot is only guessed when a column's name fits it, because a wrong column there changes the chart without anyone having picked it.

### Ranking

A template fits when every required slot has a column. Its score is the average score of its required slots plus a little for each optional slot filled, and templates are listed best first, ties in listing order. A template with a prep step doesn't fit a Python cell, since SQL cells can't read Python cells.

Each guess carries a reason, such as "Amount: `txn_amount`, a number, looks like an amount", and the list of columns whose type the slot takes, best first. The gallery's column pickers are filled from that list.

## Applying

Applying a template to a cell adds, right after that cell:

1. The prep SQL cell, if the template has one, with the id `<chart>_data`. It reads the charted cell by name.
2. The chart cell, with `data=` set to the prep cell, or to the charted cell when there is no prep.

The chart's id is the template's id, with `_2`, `_3` and so on if it's taken. An id is also taken when a SQL cell in the notebook reads a table of that name, because a cell called `waterfall` would take the place of a table called `waterfall`.

Slots left out of the mapping get the same guess the listing gives, and a column given for one slot isn't guessed for another. The cell has to have run, so its columns are known.

The file format doesn't change. Only the SQL and the filled-in spec are written, and nothing in the file refers to the template.

## Saving a chart as a template

Any chart cell can be saved as a template. The columns of its data cell that the spec uses become slots: wherever the spec names one as a field, in a `datum` expression or as a title, the slot's placeholder goes in. Columns you don't pick stay in the spec as they are.

A slot's kind comes from the column's type unless you choose one: temporal for dates and timestamps, quantitative for numbers, nominal for the rest. The column's own name becomes the slot's first `names` entry, so a table with the same column names is matched without picking anything.

A saved template has no prep step and no options. To chart a different table with one, shape that table with SQL first.

The id is made from the name. Saving over one of your own templates needs `replace`, and a built-in template's id can't be used.

## Actions

| Action | Class | Does |
| --- | --- | --- |
| `data_list_chart_templates` | read | Every template, or with `notebook` and `cell` the ones that fit that cell, best first, with a guess for each slot. `show_all` adds the ones that don't fit, each saying which slots are missing |
| `data_apply_chart_template` | write | Adds a template's cells to the notebook's file. Returns the cells, the diff and the file's SHA-256 |
| `data_save_chart_template` | write | Saves a chart cell as a template in the workspace's `charts/templates/`. Returns the YAML written |

From an MCP client, applying and saving wait for approval. The approvals screen shows the cells an apply would add as a diff of the file, and the template file a save would write, both worked out against the notebook as it is when you look.

For an MCP client the listing leaves out each template's notes, the slots' `names` and the per-slot column lists, and stays under 20,000 characters. If templates were cut to fit, a note says how many.

Applying doesn't run anything. An MCP client runs the new SQL cell with `data_run_notebook_cell`.

The errors: `chart_template_not_found`, `chart_template_exists` when a save would overwrite, `invalid_chart_template` when a chart can't be saved as one, and `chart_template_mismatch` when a column, slot or option doesn't fit.

## Routes for the web UI

These take the UI and CLI tokens. The MCP token gets 403.

| Route | Does |
| --- | --- |
| `POST /api/data/charts/preview` | A template filled in for a cell, with the rows to draw from the cell's first rows. Changes nothing |
| `POST /api/data/charts/render` | The cells a template adds, for the UI to put in the open copy of the notebook. Changes nothing |
| `POST /api/data/charts/apply-diff` | What a waiting `data_apply_chart_template` would add, for the approvals screen. Writes nothing |
| `POST /api/data/charts/save-draft` | The template file a save would write, with its path and whether it replaces one. Writes nothing |
| `POST /api/data/charts/save` | Saves a chart as a template, to the workspace or to your config folder. It's in the audit log when `log_ui_and_cli` is on |

A preview takes up to 5,000 of the cell's cached rows. A template with a prep step runs it over those rows in a DuckDB that holds nothing else, with file and network access off, so a preview never touches your sources.

## The command line

```
stelle data charts list [--for <notebook>#<cell>] [--all] [--group <group>] [--json]
```

Without `--for` it lists every template by group with its slots. With it, it lists the templates that fit that cell and the column picked for each slot, and `--all` adds the ones that don't fit and why. Skipped template files are reported on stderr.

## The gallery

The gallery opens from the Chart gallery button on a result, or from a chart cell's menu, where it charts the cell the chart draws. The tabs are All, the four groups and Yours. It shows only templates that fit until you turn on Show all, which adds the rest with the slots they're missing. The search box looks in names, questions, group names and ids.

Each tile draws a thumbnail from the cell's first 400 rows the first time it scrolls into view. Picking a tile shows a larger preview from up to 5,000 rows, a column picker per slot holding only columns that fit, and the template's options. Add to notebook puts the cells into the open copy of the notebook and runs the new SQL cell. Nothing is written to the file until you save the notebook.

Save as template is in a chart cell's menu. The dialog shows the file it would write as you fill it in.

## The built-in templates

| Group | Template | Question | Slots |
| --- | --- | --- | --- |
| Fraud and AML | `activity_heatmap` | When in the week does the activity happen? | time, with a time of day |
| | `round_amounts` | Do amounts pile up on round numbers? | amount |
| | `anomaly_bands` | Which periods fall outside the usual range? | time, value |
| | `account_velocity` | Which accounts had the busiest hour, day or week? | account, time |
| Product and games | `ab_test` | Is one variant really better, or is the gap within the noise? | variant, outcome |
| | `conversion_funnel` | How many users reach each step, and where do they drop off? | step, user, order (optional) |
| | `dau_mau` | How many users are active each day, and how many of the month's come back daily? | time, user |
| | `sources_sinks` | Is more currency entering the economy than leaving it? | time, amount |
| Finance | `candlestick` | How did the price move within each period? | time, open, high, low, close |
| | `period_over_period` | How does this period compare with the ones before it? | time, value |
| | `running_balance` | How does the balance build up over time? | time, amount |
| | `waterfall` | Which items add to the total and which take away from it? | label, amount, order (optional) |
| General | `scatter_trend` | Do two measures move together? | x, y, series (optional) |
| | `small_multiples` | How does each category move over time, on its own scale? | time, value, category |
| | `stacked_area` | How does the total split by category over time? | time, value, category |

Every one but the candlestick has a prep step.

## How to add a template

1. Write `src/stelle/data/charts/templates/<id>.yaml`. Aggregate in `prep` whenever the raw rows could be more than the 5,000 a chart draws. Name no colours.
2. Add a generator for its fixture to `scripts/fixtures/charts.py` and register it in `FIXTURES`. Give the columns names a real table would have, and put the pattern the chart exists to show into the data.
3. Write the files:

   ```sh
   uv run python scripts/make_fixtures.py charts --out tests/data/charts/fixtures
   ```

   This writes `<id>.csv` and `render/<id>.json`, the filled-in spec and the rows the chart draws.
4. In `tests/data/charts/conftest.py`, add the template to `OWN_MAPPING` with the column each slot should get from its own fixture. In `tests/data/charts/test_matching.py`, add it to `CANNOT_FIT` with a fixture it can't be drawn from and the slots that stay empty.
5. Add its id to the list of built-in templates in `tests/data/charts/test_models.py`, and raise the count in `chart-templates.test.ts`.
6. Run `uv run pytest tests/data/charts` and `pnpm -C ui test`. The Vitest render test draws every case in `render/` and fails on any Vega error or warning.

For a template that only you need, skip all of this: put the file in the workspace's `charts/templates/`, or save a chart as a template from its menu.

## Tests

- `test_models.py`: what the format accepts and refuses.
- `test_store.py`: loading from the three places, skipped files, id clashes, saving and replacing.
- `test_matching.py`: types, names, ids, distinct counts, each template against its own fixture and against one it can't fit.
- `test_render.py`: placeholders, empty optional slots, options, and the prep through the read-only guard.
- `test_notebook.py`: ranking for a cell, applying into a notebook that still round-trips, previews, and saving a chart and applying it to another table.
- `test_chart_actions.py`: the three actions through the dispatcher as `ui`, `cli` and `mcp:test`, with approvals.
- `test_chart_fixtures.py`: the fixtures in the repo are what the fixed-seed script writes.
- `tests/server/test_chart_routes.py`: each route with all three tokens.
- `tests/cli/test_data_charts.py`: `stelle data charts list`.
- `ui/packages/ui/src/components/chart-templates.test.ts`: every template compiled and drawn to SVG in Node, full size and as a thumbnail.
- `ChartGallery.test.tsx`, `SaveTemplateDialog.test.tsx` and `CellPreview.test.tsx` in the app: the gallery, the save dialog and the approval previews.
- `ui/apps/stelle/e2e/chart-gallery.spec.ts`: the gallery in a browser, three templates applied, a chart saved as a template, and every template drawn in light and dark. It runs in the manual E2E workflow.
