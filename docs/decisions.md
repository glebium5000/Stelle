# Decisions

Newest first. Each entry names the task it came from.

## STL-01 review, 2 Dec 2026

- Wider allowed licence list confirmed: MIT-0, 0BSD, PSF-2.0, CC0-1.0, Unlicense, BlueOak-1.0.0 and Zlib pass without exceptions.
- pnpm's built-in licence listing confirmed as the npm checker.
- `claude/...` branch names are fine for sessions run in Claude Code on the web.
- Session commits are rewritten with Gleb as author before they land on `main`.
- humanizer is vendored in `.claude/skills/humanizer`, so every session has it.

## STL-01, 2 Dec 2026

- Tool versions at setup. Python: uv 0.11, uv_build 0.13, Typer 0.29, ruff 0.17, pyright 1.1.414, pytest 9.2, pip-licenses 5.5, poethepoet 0.49. UI: pnpm 12.25, Vite 8.4, React 19.3, TypeScript 7.0, Tailwind 4.3, Biome 2.6, Vitest 5.1, Testing Library 16.3, happy-dom 21.
- Context7 wasn't available in the session that built this. Versions and licences were checked on PyPI and the npm registry, and APIs against the installed packages.
- `.python-version` is 3.12, the lowest supported version, so local runs and CI test the floor.
- TypeScript 7, the native compiler. `tsc --noEmit` works the same as before.
- happy-dom instead of jsdom for Vitest. Fewer dependencies, and the smoke test needs nothing jsdom adds.
- `packages/ui` holds only CSS for now: Tailwind and an empty tokens file. It gets a typecheck script when it has TypeScript.
- npm licence checker: pnpm's own `pnpm -r licenses list --json`. pnpm is MIT and already required, so this adds no dependency, and it reads pnpm's `node_modules` layout correctly. The maintained fork `license-checker-rseidelsohn` (BSD-3-Clause) was the fallback.
- Licence check: `scripts/check_licences.py`, standard library only. It reads pip-licenses (MIT) for Python and pnpm for npm, and exits 1 on a failing licence and 2 if it can't run.
- The allowed list is wider than the five licences in `CLAUDE.md`. It also passes MIT-0, 0BSD, PSF-2.0, CC0-1.0, Unlicense, BlueOak-1.0.0 and Zlib, all permissive. Two are needed today: typing_extensions is PSF-2.0 and graceful-fs is BlueOak-1.0.0. Gleb to confirm.
- `BSL-1.0` is the Boost licence, not the Business Source License, so it isn't denied. It isn't on the allowed list either, so it fails as unknown until it gets an exception.
- An exception matches on ecosystem, package name and the exact licence string. If a package changes its licence, the check fails again.
- Several PyPI classifiers on one package are treated as all applying (AND). That's the cautious reading.
- Check command: `uv run poe check` with poethepoet (MIT). It works on Windows without `make` and lives in `pyproject.toml`.
- Work branch is `claude/stelle-issue-1-emhaxd`, not `stl-01-...`, because the session could only push to that branch.

## Planning, 2 Dec 2026

- One public monorepo, MIT licence, one Python package `stelle` with extras per tool.
- Python core with FastAPI, Typer and the official MCP SDK v2; React web UI; runs as a local app in the browser; single user.
- Approvals happen in Stelle's own UI and CLI, never inside an MCP call.
- Permissive licences only. PyMuPDF, Ghostscript, psycopg, mysqlclient, pingouin and python-igraph are excluded.
- CI is lean because minutes are shared with other projects: one Linux job on pull requests and pushes to `main`; end-to-end and cross-platform checks only on manual runs and release tags.
- Reduced scope after library research: PDF/A preparation and validation, not full conversion; redaction by rasterising first; no Postman script conversion; SQL cells reactive in v1, Python cells on request.
