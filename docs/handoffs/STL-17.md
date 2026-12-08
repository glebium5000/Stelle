# STL-17 — Windows fixes from the first local test

Issue: #27

> **Fixes from the first full test on Windows 11: the MCP bridge test, explain stalling the server, symlink tests, the UI at window widths under 1280px, and some CLI and UI wording.**

**Model:** Opus 5.5

## 1. Goal

Stelle installs and runs on Windows the same as on Linux, the test suite passes there, and the rough edges found while testing it by hand are gone.

## 2. Context

Tested on Windows 11, Python 3.12.16, uv 0.13.12, Node 24, with Claude Code as the MCP client. 1393 of 1411 tests passed. By hand, the MCP loop worked end to end: tool call, pending approval, `stelle approvals approve`, audit entry, status read from a new Claude Code session, and `stelle audit verify` catching an edited line. CI runs on Linux only, so none of the failures below showed up there.

## 3. Scope

**Touch:** `src/stelle/mcp/bridge.py`, `src/stelle/data/explain.py` and a new child-process module, `src/stelle/server/app.py` (auth and UI-not-built messages), `src/stelle/cli/` (audit show, status), the editor tab strip, app shell and sources panel in the UI, tests, docs.

1. **`tests/mcp/test_bridge.py::test_bridge_end_to_end` fails on Windows.** `running_server(workspace)` is None after the bridge closes. By hand with Claude Code the server survives, so find what differs in the test and fix it at the source.
2. **`test_server_answers_while_an_explain_runs` fails on Windows.** Slowest health check 1.48s and 1.125s against a 1s limit. sqlglot holds the interpreter lock, so a slow explain on a thread stalls the server. Run explain in a child process that is ended at the time limit. Don't loosen the test.
3. **Symlink tests error without Developer Mode.** Four tests fail with WinError 1314. Skip them with a clear reason when the OS can't create links. With Developer Mode on, all 21 link tests already pass.
4. **The `not_authenticated` message points to `stelle serve`.** A server started by `stelle mcp` printed no link. Point to `stelle open`.
5. **`stelle audit show` leaves out the approval id**, so the pending and approved lines for one change aren't visibly linked.
6. **No way to see whether a server is running** for a workspace, or on which port. Add `stelle status`.
7. **The UI-not-built page says `pnpm -C ui build`**, which fails on a fresh clone without `pnpm -C ui install` first.
8. **The UI needs a 1280px window.** At 1232px the page scrolled sideways and the Run button sat past the edge.
9. **Stray arrows in the editor tab strip on Windows.** The active tab's -1px margin makes the strip overflow by a pixel, which Windows draws as scrollbars.
10. **An unavailable source only says "unavailable".** The reason is in a hover tooltip. Show it.

## 4. Out of scope

The approval model, the audit file format, the MCP tool set, the API view (STL-13).

## 5. Decision for Gleb

Add a Windows job to `e2e.yml`, manual trigger and release tags only, so this class of failure shows up before a release. Within spec section 12.

## 6. Done when

- Full `uv run pytest` passes on Windows without Developer Mode (link tests skipped with a reason) and with it.
- The explain test passes three runs in a row on Windows.
- The bridge test passes on Windows and Linux.
- `stelle audit show` prints the approval id, and `stelle status` exists.
- The UI has no sideways scroll at 1024px, and no scrollbars in the tab strip.
- Docs updated: roadmap, decisions, handoff.
