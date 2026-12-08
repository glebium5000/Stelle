# Stelle

Local tools for working with data, APIs and PDFs, built to be driven by AI agents as well as by hand. Every action an agent takes is logged and waits for your approval before it changes anything.

Three tools share one core:

- **Data workbench**: query files and databases in SQL, profile data, keep work in notebooks.
- **API client**: send and test API requests, with collections stored as plain files.
- **PDF toolkit**: view, edit and sign PDFs, and check documents for signs of tampering.

Version 0.1.0 has the data workbench. It runs in your browser: sources, a SQL editor, a results grid, profiles, explain, query history, and notebooks with SQL cells, Python cells and charts. The API client and PDF toolkit don't exist yet. [CHANGELOG.md](CHANGELOG.md) lists what's in each release.

![The data workbench: a group-by query and its result, with the profile of the transactions table beside it](docs/screenshots/readme.png)

A two and a half minute tour is in [docs/release/v0.1.0-demo.webm](docs/release/v0.1.0-demo.webm).

MIT licence.

## Install

You need [uv](https://docs.astral.sh/uv/). It fetches Python 3.12 or later if you don't have it.

Each GitHub release has a wheel with the web UI built in. Install it as a tool, with the `data` extra for the data workbench:

```sh
uv tool install "stelle[data] @ https://github.com/glebium5000/Stelle/releases/download/v0.1.0/stelle-0.1.0-py3-none-any.whl"
```

That puts `stelle` on your PATH. Check it with `stelle --version`.

`uv tool install git+https://github.com/glebium5000/Stelle` installs the Python package without the web UI, because the built UI isn't kept in the repository. `stelle serve` then shows a page saying the UI isn't built. Use the release wheel, or build the UI from a clone as below.

### From a clone

You also need Node.js 22.12 or later and pnpm.

```sh
git clone https://github.com/glebium5000/Stelle.git
cd Stelle
pnpm -C ui install
pnpm -C ui build
uv tool install ".[data]"
```

`pnpm -C ui build` puts the web UI into the Python package, so build it before you install.

## Getting started

Create a workspace and start Stelle in it:

```sh
stelle init my-work
stelle serve --workspace my-work
```

`stelle serve` starts a local server on 127.0.0.1, port 7240 or the next free one, and opens Stelle in your browser. Stop it with Ctrl+C, or with `stelle stop` from another terminal. `stelle status` says whether one is running for a workspace and on which port.

To try it, copy a CSV, Excel, Parquet or JSON file into the workspace folder, click Add source and pick the file. Write SQL in the editor and press Ctrl+Enter (⌘Enter on a Mac) to run the statement under the cursor. Ctrl+K lists every command and its shortcut.

## Notebooks

A notebook is a Markdown file in the workspace's `notebooks/` folder. Prose is ordinary Markdown, and cells are fenced code blocks:

````
```sql {#monthly_revenue}
select date_trunc('month', ts) as month, sum(amount) as revenue
from transactions group by 1 order by 1
```

```python {#growth}
df = stelle.cell("monthly_revenue")
df.assign(change=df["revenue"].pct_change())
```

```vega-lite {#revenue_chart data=monthly_revenue}
{"mark": "bar", "encoding": {"x": {"field": "month", "type": "temporal"}, "y": {"field": "revenue", "type": "quantitative"}}}
```
````

Open Notebooks in the left rail to make one or open one. A SQL cell with an id can be read by other cells as a table, and when you run it the SQL cells that read it run again. Python cells run when you run them, in one Python process per notebook, and read other cells with `stelle.cell("id")`. Charts are Vega-Lite specs, built with a small form, picked from the chart gallery or written by hand, and export as PNG or SVG. The gallery opens from any result and shows the chart templates that fit its columns, such as a waterfall, a funnel or a time series with anomaly bands. A chart of your own can be saved as a template.

Results are never written into the file, so it stays readable on GitHub and small in a diff. Saving a notebook you didn't edit leaves it byte for byte the same.

Python cells run as you, with your files and your network. Read a cell you didn't write before you run it.

`examples/demo` is a workspace with a notebook to try. Its README says how to build the data.

If you closed the browser tab, or the server was started in the background by `stelle mcp`, open the UI again with:

```sh
stelle open --workspace my-work
```

It signs the browser in with a link that works once.

## Use with Claude Code

Register Stelle's MCP bridge for a workspace:

```sh
claude mcp add stelle -- stelle mcp --workspace /path/to/my-work
```

Use the full path to the workspace. If no server is running for it, the bridge starts one in the background. That server keeps running after Claude Code exits; stop it with `stelle stop`. If you'd rather stop it with Ctrl+C, run `stelle serve` yourself before you start Claude Code.

Claude Code then has these tools:

| Tool | What it does | Approval |
| --- | --- | --- |
| `stelle_ping` | Returns the workspace name, Stelle's version and the server's uptime | None |
| `stelle_note` | Adds a line to `.stelle/notes.txt`. A demo of the approval flow | Needed |
| `approval_status` | Returns a waiting call's status and, once it has run, its result | None |

With the `data` extra installed it also has the data workbench's `data_*` tools: sixteen for sources and queries, listed in [docs/architecture/data-engine.md](docs/architecture/data-engine.md), six for notebooks, listed in [docs/architecture/notebooks.md](docs/architecture/notebooks.md), and three for chart templates, listed in [docs/architecture/chart-templates.md](docs/architecture/chart-templates.md). Claude can read notebooks, propose cells and add a chart from a template. You see each proposal as a diff before it's written, and anything that adds or runs Python asks every time.

A call that needs approval doesn't run. Claude gets back `pending` and an approval id. Approve it on the Approvals screen in the browser, or in your own terminal:

```sh
stelle approvals list --workspace /path/to/my-work
stelle approvals approve ap_3f9c0a12be47 --workspace /path/to/my-work
```

`approve` shows what the call will do and asks you to confirm. It refuses when stdin isn't a terminal, so piping `y` into it doesn't work. Once it has run, `approval_status` gives Claude the result.

If the workspace keeps its secrets in an encrypted file, start `stelle serve` yourself so it can ask for the passphrase.

## What approvals protect

Approvals stop an agent whose only tools are Stelle's. Through `stelle mcp` it can read freely, but a write, a network call or anything destructive waits for you, and every call it makes goes into the audit log. It can't approve its own requests or read the log, because its token isn't allowed to. `stelle audit verify` checks that no line of the log was changed, removed or reordered.

Approvals don't stop an agent that can also run shell commands as you, such as Claude Code with its Bash tool. That agent can read Stelle's token files, approve requests from a pseudo-terminal, read your secrets and rewrite the audit log. If you want approvals to hold, keep the agent's shell away from `stelle` and `.stelle/`.

A Python cell isn't sandboxed either. It runs as you, with your files and your network, which is why running or changing one always asks.

[docs/architecture/security.md](docs/architecture/security.md) has the details, and [docs/release/v0.1.0-security.md](docs/release/v0.1.0-security.md) lists what the 0.1.0 security review found.

## Commands

```
stelle init [path]
stelle serve [--workspace path] [--port n] [--no-browser]
stelle open [--workspace path] [--no-browser]
stelle stop [--workspace path]
stelle status [--workspace path] [--json]
stelle mcp [--workspace path]
stelle approvals list|show <id>|approve <id>|reject <id>
stelle audit show [--since] [--until] [--tool] [--actor] [--limit]
stelle audit verify
stelle secrets set|list|delete <name>
```

`--workspace` defaults to the current folder, or `STELLE_WORKSPACE` if it's set. Commands that print data take `--json`. While a server runs for the workspace, `stelle approvals` goes through it. Otherwise it works on the files in `.stelle/approvals`.

`stelle secrets set` reads the value from a hidden prompt, or from stdin when it isn't a terminal. With the `file` secrets backend, the passphrase comes from `STELLE_SECRETS_PASSPHRASE` or a prompt.

## Development

You need [uv](https://docs.astral.sh/uv/), Node.js 22.12 or later and pnpm. pnpm switches itself to the version pinned in `ui/package.json`.

```sh
uv sync --all-extras
pnpm -C ui install
uv run stelle --version
```

Run every check before you push:

```sh
uv run poe check
```

This runs ruff, pyright, pytest, Biome, `tsc --noEmit`, Vitest and the licence check. CI runs the same command.

To work on the UI, run `stelle serve` on port 7240 and sign in once, then run `pnpm -C ui dev` and open http://127.0.0.1:5173. Vite sends `/api` calls on to the server.

The Playwright tests start their own server on port 7380 with a fresh workspace:

```sh
pnpm -C ui build
pnpm -C ui e2e
```

They run in Chromium and Firefox. Set `STELLE_E2E_ROWS` to test with a bigger transactions fixture, for example 5000000. They don't run in CI on every push; the manual E2E workflow runs them.

## Documentation

[docs/index.md](docs/index.md) lists every document: the architecture pages, the design brief and spec, the decision log and the release notes.
