# Decisions

Newest first. Each entry names the task it came from.

## STL-02 review, 2 Dec 2026

- Plain-text passwords from MCP clients: keep the STL-02 behaviour (redacted on disk, held in memory, `approval_expired` after a restart) rather than refusing the call.
- The core redacts returned results as well as what it writes to disk. Moved to STL-03.
- The secret-key pattern is too broad: counts such as `max_tokens` get redacted, and an approval holding one can expire. Narrowed in STL-03.
- `FileStore` should read scrypt `r` and `p` from the file header. Fixed in STL-03.
- Accepted as built: per-entry `hash` with `prev_hash` linking and `head.json`, filelock, `ap_` ids, passphrase supplied by the caller.

## STL-02, 2 Dec 2026

- Dependencies: pydantic 2.14 (MIT), keyring 25.7 (MIT), cryptography 51 (Apache-2.0 or BSD-3-Clause) and filelock 4.3 (MIT). Licences checked on each project's PyPI page. keyring pulls in jaraco.classes, jaraco.context, jaraco.functools, more-itertools (MIT), SecretStorage (BSD-3-Clause) and jeepney (MIT); cryptography pulls in cffi (MIT-0) and pycparser (BSD-3-Clause). The licence check passes.
- Context7 wasn't available in this session. APIs were checked against the installed packages.
- File lock: filelock, not portalocker. It's MIT, has no dependencies of its own and works the same on Windows.
- Canonical JSON for the audit log: `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)`, encoded as UTF-8. Each line is written in that form.
- The spec says `prev_hash` is the SHA-256 of the previous line. Each entry has a `hash` field, the SHA-256 of its canonical JSON without `hash`, and `prev_hash` is the previous entry's `hash`. Same protection, and each line can be checked alone.
- A hash chain can't see lines cut off the end, so `.stelle/audit/head.json` records the entry count and last hash. If the log is shorter than the head says, `verify()` reports it and appends stop with `audit_chain_broken`.
- Approval ids are `ap_` plus 12 random hex characters, for example `ap_3f9c0a12be47`. Short enough to type in `stelle approvals approve`. Anything else is treated as not found, which also stops path tricks.
- An approval is marked approved and saved before the action runs, so a second approve can't run it twice. If the action fails, the approval stays approved with the error stored.
- When a call is approved, the action's context actor is the MCP client that asked. The audit entry for the decision has the decider as `actor` and the client as `approval.requested_by`.
- Pending calls are audited with `approval: {id, decision: "pending"}` and calls run under a session allowance with `approval: {decision: "allowed_for_session"}`. Granting and revoking allowances are audited as tools `session_allow` and `session_revoke`.
- Only `ui` and `cli` can approve, reject or change allowances. An MCP actor gets `approval_not_allowed`.
- Allowances live on the `Dispatcher`, one per process, so they end when the server stops.
- Failed MCP calls are audited too, including unknown actions and invalid arguments, with `result: {status: "error", code, message}`.
- Redaction applies to everything written to disk: audit entries and approval files. Values under secret-like keys are scrubbed from the rest of the record as well. Booleans and nulls under those keys are kept (`used_secret: true` isn't a secret). Values under 4 characters are redacted under their key but not searched for elsewhere.
- A password passed to an MCP call as plain text is written to the approval file as `[redacted]`. The real value stays in memory in the process that created the approval. If that process has stopped, approving fails with `approval_expired` and the call has to be made again. Gleb to confirm, or decide that MCP calls with plain-text secrets should be refused outright.
- Results returned by `Dispatcher.call` aren't redacted, since an action may legitimately need to return data. Keeping secrets out of HTTP, CLI and MCP responses is left to STL-03. Gleb to confirm.
- Approval results store the full output model (redacted), because `approval_status` has to return it. The audit log keeps only the summary from the action's `audit` function.
- Audit `args` and `result` are truncated: strings past 1,000 characters and lists past 100 items. Approval files aren't truncated, since approving needs the full arguments.
- keyring has no list operation, so the keyring backend keeps an index of names (never values) in an extra entry, `.index`, under the `stelle` service.
- keyring doesn't ship an in-memory backend. The tests define a small one and pass it to `KeyringStore` directly; its priority raises, so keyring never picks it on its own.
- Secret names are 1 to 64 letters, digits, hyphens or underscores. The env backend upper-cases the name and turns hyphens into underscores, and lists names in lower case.
- The `file` backend defaults to `.stelle/secrets.enc` and can be moved with `[secrets] file`. scrypt uses n=2^15, r=8, p=1; n is stored in the file with the salt. The file is written with mode 0600.
- `open_store` for the `file` backend needs a passphrase from the caller. How the server or CLI asks for it is STL-03's call.
- Settings: `[secrets] backend` and `file`, `[audit] log_ui_and_cli` (default off), `[duckdb] memory_limit` and `temp_directory`. Unset DuckDB values are left out of the file; `temp_directory` then means `.stelle/cache/duckdb`. Unknown keys fail with `invalid_settings`.
- Error codes added beyond the brief: `invalid_settings`, `invalid_actor`, `action_already_registered`, `approval_not_allowed`, `approval_expired`, `allowance_not_permitted`, `invalid_secret_name`, `secret_store_read_only`, `wrong_passphrase` and `internal_error`. `approval_required` is defined but unused; pending calls return a result instead of raising.
- `tests/` and `tests/core/` are packages now, so core tests import shared helpers from `tests.core.helpers`.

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
