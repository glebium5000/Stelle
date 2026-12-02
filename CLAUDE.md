# Stelle

Local data workbench, API client and PDF toolkit with one shared core. Read `docs/spec-core.md` before changing anything in `src/stelle/core`, `server`, `cli` or `mcp`. Read the brief for the tool you are working on.

## Rules

- Logic lives in the core. HTTP routes, CLI commands and MCP tools only call core functions.
- Every core function declares its action class (read, write, network, destructive). Anything other than read goes through the approval queue when called from MCP.
- Secrets are referenced as `secret:<name>` and resolved only at the moment of use. Never log, return or print a secret value.
- Before adding a dependency, check its licence on the project's own page. Permissive licences only (MIT, BSD, Apache-2.0, ISC, MPL-2.0). Never add PyMuPDF, Ghostscript, psycopg, mysqlclient, pingouin or python-igraph.
- Write tests with the code. A feature is not done until its tests pass locally and in CI.
- CI minutes are shared with other projects. Run the local checks before pushing, push once per task where you can, and never add scheduled workflows, matrix builds on ordinary pushes, or larger runners. See spec section 12.
- Confirm library APIs with Context7 before using them. If it isn't available, check the package's own docs or installed types, and say so in the PR. MCP SDK v2, DuckDB 2.0 and Tailwind 4 changed recently.
- Use only `ui/packages/ui` for UI primitives. Don't add another component library.
- Keep commits small and focused.

## How work arrives

Each task is a GitHub issue titled `STL-NN — <task>` and labelled `stelle`. The issue is the brief: follow its scope and don't touch what it rules out.

1. Branch from `main` as `stl-NN-short-name`. In Claude Code on the web, use the `claude/...` branch the session gives you.
2. Do the work, with tests.
3. Open a pull request titled `STL-NN: <what it does>` whose description starts with `Closes #<issue>`. Say what's in it, any new dependencies and their licences, decisions Gleb needs to make, and what was and wasn't checked.
4. Don't merge it. Gleb reviews first.
5. Update `docs/roadmap.md`, log decisions in `docs/decisions.md` under the task ID, and save the issue's brief as `docs/handoffs/STL-NN.md`.

## Writing

All prose follows `docs/voice.md`: READMEs, docs, UI text, error messages and commit messages. Run the humanizer skill (in `.claude/skills/humanizer`) in embedded mode on it before committing. Describe only what is built.

## Commands

- `uv sync --all-extras` to set up Python; `pnpm install` in `ui/`
- `uv run pytest`, `uv run ruff check`, `uv run pyright`
- `pnpm -C ui test`, `pnpm -C ui lint`, `pnpm -C ui e2e`
- `uv run stelle serve --workspace examples/demo`
