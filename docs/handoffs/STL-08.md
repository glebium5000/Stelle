# STL-08 — Profile, explain, approvals and audit in the UI

Issue: #13

> **Finishes the Data view and adds the approvals and audit screens. No notebooks or charts: those are STL-07, which comes after this.**

**Model:** Opus 5.5

## 1. Goal

Everything the engine can do is usable from the browser. You see a profile of any table, get a breakdown of any query linked to the SQL, format SQL, and handle Claude's requests: see what's pending, approve or reject it, allow a class of action for the session, and check the audit log. The UI gets its own typeface, and the loose ends from the STL-05 and STL-06 reviews are closed.

## 2. Context

Read first: `CLAUDE.md`, `docs/design.md`, `docs/architecture/data-engine.md` (profile and explain formats), `docs/architecture/security.md`, `docs/spec-core.md` sections 5 and 6, `docs/decisions.md` (the STL-05 and STL-06 review entries), and the vendored skills in `.claude/skills/`.

## 3. Scope

**Touch:** `ui/`, `src/stelle/server/`, `src/stelle/core/settings.py`, `src/stelle/data/profile.py` and `src/stelle/data/actions.py`, `scripts/check_licences.py`, tests, `.github/workflows/e2e.yml` (extend the Playwright job), docs in section 6.

### Data view

- **Schema and autocomplete** switch to `data_schema`: one call instead of one per table.
- **Profile panel** beside the results, opened from the schema tree or a result's source table. One row per column: type, null rate, distinct count, min and max, a small histogram, top values on expand, and the flags with their reasons. Shows when a profile is cached, sampled or still running. Refresh button. A profile started by an import shows up when it finishes.
- **Explain** button and shortcut. A panel lists the breakdown in reading order: tables, joins, filters, grouping, output columns. Hovering an item highlights its span in the editor, and clicking it selects the span. Warnings and parse errors appear in the panel with the position marked in the editor.
- **Format** button and shortcut using `data_format_sql`. When the action returns the SQL unchanged with a note, show the note and leave the editor alone.

### Approvals screen

- Pending requests first, newest at the top, then decided ones. Each shows the action, the actor (which MCP client), the one-line summary, the arguments as stored (redacted), and when it was made.
- Approve and Reject on each pending one. After approving, show the result or the error.
- Session allowances: switches for `write` and `network`, with a line saying they last until the server stops. No switch for `destructive`.
- The pending count in the shell updates within a few seconds of a new request, and a toast appears.

### Audit screen

- Table of entries, newest first, filterable by date range, action and actor, with paging.
- Entry details: arguments as logged, approval decision, result summary, file hashes.
- "Verify chain" runs `GET /api/audit/verify` and shows either "Chain intact, N entries" or the first broken line and why.

### Typeface

- Allow the SIL Open Font Licence (OFL-1.1) in `scripts/check_licences.py` for font packages only: packages under `@fontsource/` and `@fontsource-variable/`. Everything else with OFL still fails. Test both cases.
- Use the frontend-design skill to pick one family (two at most) with proper tabular figures and good legibility at 13px, self-hosted through Fontsource. Update `docs/design.md` with the choice and why.

### Back end loose ends

- **Sampling settings:** add `sample_above` and `sample_rows` to the `[data]` section of `stelle.toml` (`core/settings.py`), still overridable per call.
- **Faster sampling:** try `USING SAMPLE` per profile query instead of building a temp table. Keep whichever is faster at 5 million and 20 million rows with similar accuracy, and record the timings in `docs/decisions.md`. The 20-million-row test is marked `slow`.
- **Explain for MCP:** if an MCP caller's explain output is over 20,000 characters, drop the spans first, then trim items, and say so in a note. The UI always gets the full output.
- **Tool descriptions:** reread every data action's docstring as Claude will see it in Claude Code. Each should say when to use it, what it returns, and whether it needs approval, in two or three sentences.

**Don't touch:** `src/stelle/mcp/`, the dispatcher, approvals, audit and secrets modules in `core/`, `ci.yml`.

**Dependencies:** Fontsource packages for the chosen typeface. Check licences on their own pages.

## 4. Acceptance criteria

- Profiling `transactions` from the UI shows the burst week in the `ts` histogram and 100, 500 and 1,000 as the top values of `amount`.
- Explaining a three-table join with a CTE, a filter and a group-by highlights the right text for every item in the panel.
- An MCP request (sent with the MCP token over HTTP in the test) appears in Approvals within 5 seconds. Approving it in the UI runs it and shows the result. Rejecting another records the rejection and runs nothing.
- Turning on the `write` allowance lets the next MCP write through, and the grant is in the audit log. `destructive` can't be allowed.
- Verify chain reports intact on a clean log and names the broken line after a test edits one.
- The licence check passes with the font, and still fails for an OFL package outside `@fontsource`.
- The Playwright test is extended with the approval flow and the explain highlight, and passes in the manual E2E workflow.
- Screenshots of the profile panel, explain panel, approvals and audit screens in light and dark, in `docs/screenshots/stl-08/` and shown in the PR.
- `uv run poe check` passes and `ci.yml` stays under 5 minutes.

## 5. Tests

Vitest for the new panels and screens (including the span highlighting and the approvals polling), server tests for any new route with all three tokens, settings tests, the licence check tests, and the sampling comparison.

## 6. Finish by

Open a PR titled `STL-08: profile, explain, approvals and audit in the UI` starting with `Closes #<this issue>`, and **don't merge it**. Update `docs/roadmap.md`, log decisions in `docs/decisions.md` under STL-08, update `docs/architecture/security.md` with the one-time sign-in links, the secrets route and a table of what each token can call, update `docs/design.md`, and save this brief as `docs/handoffs/STL-08.md`. Run humanizer on all new prose, including UI text.
