# STL-02 — Core: workspace, actions, approvals, audit log and secrets

Issue: #3

> **Core library only. No HTTP server, CLI commands, MCP server or data features. Those are STL-03 onwards.**

**Model:** Fable 5.2

## 1. Goal

`src/stelle/core` gives every later tool the same foundation: a workspace, settings, errors, a registry of actions with their action class, a dispatcher that decides whether an action runs or waits for approval, the approval queue, the audit log, and the secret store. All of it is tested without a server.

## 2. Context

Read first: `CLAUDE.md`, `docs/spec-core.md` sections 1 and 3 to 7, `docs/decisions.md`.

The dispatcher is the piece everything else depends on. HTTP routes, CLI commands and MCP tools in later tasks will only ever call `dispatcher.call(...)`. Get its shape right; the rest follows from it.

## 3. Scope

**Touch:** `src/stelle/core/`, `tests/core/`, `pyproject.toml` (dependencies), docs listed in section 6.

- **Workspace** (`core/workspace.py`): `Workspace.init(path)` creates the layout from spec section 3, including `.gitignore` with `.stelle/`. `Workspace.open(path)` validates it and fails with a clear error if the folder isn't a workspace. Exposes paths (`notebooks`, `collections`, `recipes`, `state`, `audit_file`, `approvals_dir`, `cache_dir`). Nothing else in the codebase builds these paths by hand.
- **Settings** (`core/settings.py`): Pydantic model for `stelle.toml` with defaults, loaded and saved with `tomllib` and a small writer. Include fields later tasks need: secret backend, audit of UI and CLI actions (default off), DuckDB `memory_limit` and `temp_directory`.
- **Errors** (`core/errors.py`): `StelleError` with a stable `code` and a message that says what went wrong and what to do next. Start with `not_a_workspace`, `workspace_exists`, `action_not_found`, `invalid_arguments`, `approval_required`, `approval_not_found`, `approval_already_decided`, `secret_not_found`, `secret_backend_unavailable`, `audit_chain_broken`.
- **Action registry** (`core/actions.py`): a decorator that registers a core function with a name (for example `data_query`), an action class (`read`, `write`, `network`, `destructive`), a Pydantic input model, a Pydantic output model, and a function that turns the input into a one-line, human-readable summary for the approvals screen. Registering the same name twice is an error.
- **Dispatcher** (`core/dispatcher.py`): `call(name, args, actor)`, where `actor` is `mcp:<client>`, `ui` or `cli`.
  - Validates `args` against the input model.
  - `ui` and `cli` calls run directly.
  - `mcp` calls to `read` actions run directly. Calls to `write` and `network` actions run directly only if that class is allowed for the session; otherwise they create a pending approval and return `{status: "pending", approval_id, summary}`. `destructive` actions always create a pending approval.
  - Every `mcp` call, and every approval decision, writes one audit entry. `ui` and `cli` calls are audited only when the setting is on.
- **Approval queue** (`core/approvals.py`): pending changes stored as JSON in `.stelle/approvals/<id>.json` with action name, validated arguments, summary, actor, created time and status. `list`, `get`, `approve`, `reject`. Approving runs the action through the registry and stores the result or the error with the approval. A decided approval can't be decided again. Session allowances for `write` and `network` live in memory only, are audited when granted, and can never cover `destructive`.
- **Audit log** (`core/audit.py`): append-only JSON Lines at `.stelle/audit/audit.jsonl` with the fields in spec section 6. Hash each entry over its canonical JSON (sorted keys, no extra spaces) including `prev_hash`; the first entry's `prev_hash` is 64 zeros. Appends are safe when two processes write at once: use a file lock. `verify()` returns ok or the first broken line number and why. `read(filters)` filters by date range, action name and actor. Results are summaries only: row counts, status codes, file names and hashes, never row data or bodies.
- **Secrets** (`core/secrets.py`): the `SecretStore` interface and three backends.
  - `keyring`: the OS keychain via the `keyring` package, service name `stelle`. If no backend is available, raise `secret_backend_unavailable` with advice to switch to `env` or `file`.
  - `env`: reads `STELLE_SECRET_<NAME>`. Read-only.
  - `file`: an encrypted file unlocked by a passphrase, using `cryptography` (Fernet with a key derived by scrypt). Store the salt in the file. Never write the passphrase or a derived key to disk.
  - `resolve(value)`: turns `secret:<name>` into the value and leaves anything else alone. It's the only way core code reads a secret.
- **Redaction:** before anything is written to the audit log or an approval file, any value that came from `resolve()` is replaced by `secret:<name>`, and values under keys that look like secrets (`password`, `token`, `secret`, `authorization`, `api_key`, case-insensitive) are replaced by `[redacted]`. Belt and braces.

**Don't touch:** `server`, `cli` commands beyond what exists, `mcp`, `data`, `api`, `pdf`, the UI, CI workflows.

**Dependencies:** `pydantic`, `keyring`, `cryptography`, and one file-locking package (`filelock` or `portalocker`). Check each licence on its own project page before adding it; `cryptography` is dual Apache-2.0 or BSD. Record them in the PR.

## 4. Acceptance criteria

- `Workspace.init` then `Workspace.open` on a temp folder works; `open` on an ordinary folder raises `not_a_workspace`.
- A test registers four dummy actions, one per class, and shows the dispatcher routes each correctly for `ui`, `cli` and `mcp:test` actors, with and without a session allowance.
- Approving a pending `write` runs it once and stores the result; approving it again raises `approval_already_decided`; rejecting stores the decision and doesn't run it.
- A session allowance for `write` lets `mcp` writes through and is itself in the audit log; no allowance ever lets a `destructive` action through.
- The audit chain verifies after 1,000 entries written from two processes at once, and editing, deleting or reordering any line makes `verify()` report that line.
- **Secret test:** a fixture stores a known secret, runs actions whose arguments reference it as `secret:<name>` and contain it under a `password` key, approves and rejects some, then asserts the raw value appears nowhere in the audit file, the approvals folder or captured logs.
- The `file` backend round-trips secrets, fails cleanly on a wrong passphrase, and the file on disk doesn't contain any secret in plain text.
- `keyring` backend tests use keyring's in-memory test backend, so they pass in CI without a desktop session.
- `uv run poe check` passes. Pyright strict stays on.

## 5. Tests

Unit tests for each module under `tests/core/`, plus the integration tests in section 4. Use `tmp_path` everywhere; nothing writes outside it.

## 6. Finish by

Open a PR titled `STL-02: core workspace, actions, approvals, audit and secrets` starting with `Closes #<this issue>`, and **don't merge it**. Update `docs/roadmap.md` (STL-02 to "In review"), log choices in `docs/decisions.md` under STL-02 (file lock package, canonical JSON format, approval id format, anything in the spec you had to interpret), add a short `docs/architecture/core.md` describing how a call flows through the dispatcher, and save this brief as `docs/handoffs/STL-02.md`. Run humanizer on the new docs.
