# Stelle

Local tools for working with data, APIs and PDFs, built to be driven by AI agents as well as by hand. Every action an agent takes is logged and waits for your approval before it changes anything.

Three tools share one core:

- **Data workbench**: query files and databases in SQL, profile data, keep work in notebooks.
- **API client**: send and test API requests, with collections stored as plain files.
- **PDF toolkit**: view, edit and sign PDFs, and check documents for signs of tampering.

Status: early development. Nothing is ready to use yet.

MIT licence.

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
