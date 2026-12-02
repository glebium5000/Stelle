# STL-01 — Repo scaffold, tooling and lean CI

Issue: #1

> **Scaffold only. No core logic, server, MCP or data features. Those are STL-02 onwards.**

**Model:** Opus 5.5

## 1. Goal

The repo has the layout from `docs/spec-core.md` section 2, working Python and UI tooling, local checks that pass, and one lean CI workflow, so every later task starts from a clean base.

## 2. Context

Read first: `CLAUDE.md`, `docs/spec-core.md` (sections 2, 11, 12), `docs/brief-data-stage1.md` (session plan), `docs/voice.md`.

- CI minutes are shared with another project on this account. Keep CI to what spec section 12 describes and no more.
- Confirm current versions and APIs with Context7 before pinning: uv, ruff, pyright, Typer, Vite, React 19, Tailwind 4, Biome, Vitest.
- The repo is public. Nothing personal or work-related goes in it.

## 3. Scope

**Touch:**

- **Python package** with uv: `pyproject.toml` for package `stelle`, Python 3.12+, src layout as in the spec (`core`, `data`, `api`, `pdf`, `server`, `cli`, `mcp` as empty packages with a docstring each). Extras `data`, `api`, `pdf` declared but empty for now.
- **CLI stub:** Typer app with `stelle --version` and `stelle --help`. Entry point registered in `pyproject.toml`. Nothing else.
- **Python tooling:** ruff (lint and format) and pyright config in `pyproject.toml`, pytest with one smoke test for the CLI.
- **UI workspace** in `ui/` with pnpm: `apps/stelle` (Vite, React 19, TypeScript) showing a single placeholder page, and `packages/ui` set up with Tailwind 4 and an empty tokens file. Biome for lint and format, Vitest with one smoke test.
- **Licence check:** `scripts/check_licences.py` (or similar) that runs pip-licenses on the Python environment and an npm licence checker on `ui/`, failing on GPL, AGPL, LGPL, SSPL, BSL, Commons Clause or unknown licences, with an allow-list read from `docs/licence-exceptions.md`. The common `license-checker` npm package has had no release since 2019: pick a maintained alternative, check its own licence, and record the choice in `docs/decisions.md`.
- **One command for all local checks**, for example `uv run poe check` or a `Makefile` target, that runs ruff, pyright, pytest, Biome, `tsc --noEmit`, Vitest and the licence check.
- **`.github/workflows/ci.yml`** exactly as spec section 12 says: one `ubuntu-latest` job, triggered on pull requests to `main` and pushes to `main`, `paths-ignore` for `docs/**` and `**/*.md`, `concurrency` with `cancel-in-progress: true`, uv and pnpm caching, `timeout-minutes: 15`. It runs the same check command as local.
- **Stub `e2e.yml` and `release.yml`** with `workflow_dispatch` and tag triggers only, each with a single placeholder step. No schedules.
- **Repo hygiene:** `.gitignore` for Python, Node, `.stelle/` and OS files; `.editorconfig`; `docs/licence-exceptions.md` (empty table); `docs/handoffs/` folder.
- **README:** add a short "Development" section with setup and the check command. Keep the rest as it is. Follow `docs/voice.md`.

**Don't touch:** anything inside `core`, `server`, `mcp`, `data`, `api` or `pdf` beyond the empty packages; no FastAPI, DuckDB or MCP dependencies yet; `LICENSE`.

## 4. Acceptance criteria

- From a fresh clone: `uv sync` and `pnpm -C ui install` succeed, and `uv run stelle --version` prints the version.
- The single check command passes locally.
- Adding a GPL package locally makes the licence check fail with a clear message. Test this, then remove it; don't commit it.
- CI passes on the pull request in under 5 minutes. Put the measured time in the PR description.
- A push that changes only Markdown does not trigger CI.
- No workflow runs on a schedule or on more than one OS outside release tags.

## 5. Tests

- Python: CLI smoke test (`--version`, `--help`).
- UI: placeholder page renders.
- Licence check: a unit test for the allow-list parsing and the licence matching rules.

## 6. Finish by

Open a PR titled `STL-01: repo scaffold, tooling and lean CI` starting with `Closes #<this issue>`, and **don't merge it**. Update `docs/roadmap.md` (STL-01 to "In review"), log choices in `docs/decisions.md` under STL-01 (tool versions, the npm licence checker, the check command), and save this brief as `docs/handoffs/STL-01.md`.
