# STL-09 — Hardening and v0.1.0 release

Issue: #17

> **No new features. Close the open items from the stage 1 reviews, prove the brief's done criteria, harden, and prepare v0.1.0. Gleb tags the release after merge.**

**Model:** Opus 5.5

## 1. Goal

Data workbench stage 1 is something you can install from GitHub on Windows, macOS or Linux and trust: every "Done when" item in `docs/brief-data-stage1.md` is checked and recorded, the known weak spots are fixed, a security review has been done, and the docs, changelog and a demo video are ready for `v0.1.0`.

## 2. Context

Read first: `CLAUDE.md`, `docs/brief-data-stage1.md` (Done when), `docs/decisions.md` (every review entry from STL-02 to STL-07), `docs/architecture/`, `docs/voice.md`, and the vendored skills.

## 3. Scope

**Touch:** anything needed for the items below. Keep each fix small and tested. Don't refactor for its own sake.

### Open items from the reviews

1. **Explain limits.** About 1,000 chained `OR`s hit Python's recursion limit; 300+ output columns ran for minutes. Add input limits (statement length, expression depth, number of items) and a time limit, both in settings. Over a limit, return a clear `explain_too_complex` error, never `internal_error` or a hang. The server must stay responsive while an explain runs.
2. **Link or import in the tree.** `SchemaSource` carries the mode, and the Sources tree shows it again.
3. **Notebook drafts.** Unsaved notebook edits are written to `.stelle/drafts/` as you type (debounced) and offered back after a restart. Saving or discarding removes the draft.
4. **Auditing UI and CLI changes.** With `log_ui_and_cli` on, notebook save, create, rename and delete, setting a secret (name only), and source changes made from the UI write audit entries with actor `ui` or `cli`. They don't become MCP tools.
5. **Windows.** Cancelling a Python cell and a long query both work on Windows. Check the kernel interrupt path, file locking, path handling and `stelle stop` there.

### Prove the done criteria

Go through every "Done when" line in `docs/brief-data-stage1.md`. For each, record how it was checked, the result and the date in a new `docs/release/v0.1.0-checklist.md`. Two that haven't been checked yet:

- A group-by over a Parquet file larger than 4 GB with `memory_limit` at 2 GB. Mark the test `slow`; run it locally and record the time and peak memory.
- Scrolling a 5-million-row result to the end in the browser stays under 500 MB and never holds more than three pages. Add a Playwright test with a 5M fixture, run in the manual E2E workflow only.

Where something fails, fix it or write down plainly why it's deferred.

### Cross-platform release workflow

- `release.yml` (tags `v*` only): build the UI, build the wheel and sdist with the UI inside, then on Linux, Windows and macOS install the wheel into a clean environment and run a smoke test: `stelle --version`, `stelle init`, `stelle serve --no-browser`, `GET /api/health`, one query through the API, `stelle stop`. Attach the wheel and sdist to a GitHub release with notes from `CHANGELOG.md`.
- Add Firefox to the manual E2E Playwright job.
- Add a `workflow_dispatch` trigger to `release.yml` that runs everything except publishing, so it can be tried before tagging.
- Don't publish to PyPI.

### Security review

Run `/security-review` over the whole repo and fix what it finds that matters. Also check by hand and test:

- Path traversal on every route and action that takes a path (`..`, absolute paths, symlinks out of the workspace, Windows drive letters and UNC paths).
- That nothing binds to anything but 127.0.0.1.
- Token handling: tokens never logged; `server.json` and `cli.json` stay 0600 on POSIX and are restricted to the user on Windows.
- Large or hostile inputs: huge CSV lines, deeply nested JSON, zip-bomb Excel files, SQL that makes huge results. Each should fail cleanly, not exhaust memory.
- The secret-leak test across HTTP, CLI, MCP, the audit log, approvals, history, notebooks and drafts.

Record findings and fixes in `docs/release/v0.1.0-security.md`, including what was accepted and why.

### Docs and release material

- README: what Stelle is, a screenshot, install from GitHub (`uv tool install git+https://github.com/glebium5000/Stelle`), getting started, use with Claude Code, what approvals do and don't protect, and links to the docs. Only what exists.
- `docs/index.md` linking every doc.
- `CHANGELOG.md` with a `0.1.0` entry.
- Version set to `0.1.0` in the Python package and the UI.
- **Demo video:** a Playwright script that drives a 2 to 3 minute tour (add a source, query, profile, explain, a notebook with a chart, Claude's request waiting in Approvals and being approved through the API, the audit chain verified) and records it as video at 1440 px. Save it to `docs/release/` (or attach it to the PR if it's over 10 MB) with a short caption file.
- Run humanizer on every changed doc.

**Don't touch:** the action, approval and audit designs beyond the fixes above. No new features.

## 4. Acceptance criteria

- Every line in the checklist is checked, or deferred with a reason Gleb can accept.
- The explain limits hold: the two failing cases return `explain_too_complex` within the time limit, and the server answers other requests meanwhile.
- `release.yml` via `workflow_dispatch` passes on all three operating systems.
- The E2E workflow passes with Chromium and Firefox, including the 5M scroll test.
- The security review document lists every finding with its fix or the reason it's accepted.
- Installing from a clean clone with the README's steps works.
- `uv run poe check` passes and `ci.yml` stays under 5 minutes.

## 5. Tests

A test for each fix, the two new slow or E2E tests, the security cases above as tests where they can be, and the release smoke test.

## 6. Finish by

Open a PR titled `STL-09: hardening and v0.1.0` starting with `Closes #<this issue>`, and **don't merge it**. Update `docs/roadmap.md` and `docs/decisions.md`, save this brief as `docs/handoffs/STL-09.md`, and say in the PR exactly what's left for Gleb: review, merge, then tag `v0.1.0`.


---
_Generated by [Claude Code](https://claude.ai/code)_
