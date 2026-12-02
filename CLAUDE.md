# Stelle

Local data workbench, API client and PDF toolkit with one shared core. Read `docs/spec-core.md` before changing anything in `src/stelle/core`, `server`, `cli` or `mcp`. Read the brief for the tool you are working on.

## Rules

- Logic lives in the core. HTTP routes, CLI commands and MCP tools only call core functions.
- Every core function declares its action class (read, write, network, destructive). Anything other than read goes through the approval queue when called from MCP.
- Secrets are referenced as `secret:<name>` and resolved only at the moment of use. Never log, return or print a secret value.
- Before adding a dependency, check its licence on the project's own page. Permissive licences only (MIT, BSD, Apache-2.0, ISC, MPL-2.0). Never add PyMuPDF, Ghostscript, psycopg, mysqlclient, pingouin or python-igraph.
- Write tests with the code. A feature is not done until its tests pass in CI.
- Confirm library APIs with Context7 before using them. MCP SDK v2, DuckDB 2.0 and Tailwind 4 changed recently.
- Use only `ui/packages/ui` for UI primitives. Don't add another component library.
- Keep commits small and focused.

## Writing

All prose follows `docs/voice.md`: READMEs, docs, UI text, error messages and commit messages. Run the humanizer skill in embedded mode on it before committing. Describe only what is built.

## Commands

- `uv sync --all-extras` to set up Python; `pnpm install` in `ui/`
- `uv run pytest`, `uv run ruff check`, `uv run pyright`
- `pnpm -C ui test`, `pnpm -C ui lint`, `pnpm -C ui e2e`
- `uv run stelle serve --workspace examples/demo`
