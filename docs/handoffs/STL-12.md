# STL-12 — OAuth 2.0, SigV4 and MCP

Issue: #22

> **OAuth 2.0, AWS SigV4, the rest of the API client's MCP behaviour, and the redaction fixes from the STL-10 review. No import or export, no UI: those are STL-11 and STL-13.**

**Model:** Opus 5.5

## 1. Goal

The API client can call APIs that need OAuth 2.0 or AWS signing, with tokens kept in the secret store and refreshed on their own. Claude can use the whole API client through MCP, and nothing secret reaches it, including tokens someone pasted straight into a request file.

## 2. Context

Read first: `CLAUDE.md`, `docs/brief-api-stage1.md` (the Auth and MCP tools sections and the STL-12 row), `docs/architecture/api-engine.md`, `docs/architecture/security.md`, and the STL-10 and STL-10 review entries in `docs/decisions.md`. Secret host binding, `uses` and `secret_not_declared` come from STL-10; OAuth tokens follow the same rules.

STL-11 runs at the same time and also adds to `src/stelle/api/actions.py` and the `stelle api` commands. Put your code in new modules and keep your edits to those two files to added blocks, so the rebase stays small.

## 3. Scope

**Touch:** `src/stelle/api/` (new `oauth.py` and `sigv4.py`, plus the auth, redaction and action code), one server route for the OAuth redirect, `src/stelle/cli/` for the new commands, the `api` extra in `pyproject.toml`, `tests/api/`, docs in section 6.

### OAuth 2.0

- Client credentials, and authorisation code with PKCE (S256 only). Use Authlib; check its licence on its own page.
- Auth settings in the request, folder or collection file: token URL, authorisation URL, client id, scopes, audience, and the client secret as a `{{secret:name}}` reference.
- The PKCE redirect lands on `/oauth/callback` on the local Stelle server. That route only hands the code to a core function; check `state` and refuse a second use of it. `stelle api auth login <collection>/<path>` opens the browser and waits.
- Tokens go into the secret store under a name derived from the collection and auth settings, with the token URL's host and the API's host added to its host list. Refresh tokens too. Nothing token-shaped goes into the collection files or history.
- A token near expiry is refreshed before the send. A 401 after a fresh token isn't retried in a loop.
- Starting the PKCE flow is `ui` and `cli` only: Claude can't open a login in someone's browser. A send that uses a stored token works from MCP and always asks, like any send with a secret. Its `uses` includes the token's name; `api_read_request` returns it.
- `stelle api auth status` shows "token set, expires at ..." and never the token.

### AWS Signature Version 4

- Access key and secret key as `{{secret:name}}` references, optional session token, region and service.
- Pick botocore's signer or requests-aws4auth, or write the signer if both are too heavy; record the sizes and licences you compared.
- Test against AWS's published SigV4 test suite vectors. Put the vectors in `tests/api/fixtures/sigv4/` with their licence and source noted.
- The signature covers the request as it's finally sent, after variables and after STL-10's redirect handling strips headers.

### Fixes from the STL-10 review

- A value that is only a `{{variable}}` template, or only `{{secret:name}}`, isn't a secret and comes back unredacted from `api_read_request`, so Claude can see which variable a field uses.
- A literal token, password or key written straight into a request file stays hidden from MCP callers. That includes API key auth's `value`, which STL-10 missed because its key name doesn't match the redactor's list. Hide it by its place in the auth model, not by name.
- `api_read_request` marks each field that holds a literal secret, so the UI in STL-13 can offer to move it.
- A core function that moves a literal value into the secret store and puts `{{secret:name}}` in its place, with a host list. `ui` and `cli` only, like setting host lists. Add `stelle api secrets move <collection>/<path> <field> <name> --host <host>...`.

### MCP behaviour

- Go over every API action against the brief's MCP tools table: docstrings written for Claude, output caps (20,000 characters of body, 200 array items, with a note on how to read more), and `Authorization`, `Cookie`, `Set-Cookie` and `Proxy-Authorization` values hidden. Add anything missing.
- Refusal tests for secret host binding from `ui`, `cli` and `mcp:test`, with and without the `network` allowance, with OAuth tokens and SigV4 keys as well as plain secrets.
- Tests that MCP can't reach Stelle's own port by any route: a direct URL, a redirect, a name that resolves to localhost, an IPv6 loopback and a decimal IP.

### Test setup

A fake OAuth 2.0 provider in `tests/api/oauth_server.py`: client credentials, PKCE with consent given automatically, refresh, expiry on demand, and wrong `state`. Drive the PKCE flow in tests with httpx following the redirects; the browser test is STL-13's.

**Don't touch:** `src/stelle/data/`, the UI, the dispatcher, approvals and audit modules except to reuse them, the collection file format beyond adding the new auth types, `ci.yml`.

**Dependencies (in the `api` extra):** Authlib, and whichever SigV4 option you pick. Check each licence on its own page.

## 4. Acceptance criteria

- Client credentials and PKCE both get a token from the fake provider, store it, send with it, refresh it on expiry, and never write it to files, history, the audit log, approvals, MCP results, errors or logs. Add these to the secret-leak test.
- A forged or reused `state` on `/oauth/callback` is refused.
- Every SigV4 test vector in the suite passes.
- `api_read_request` from MCP shows `{{name}}` and `{{secret:name}}` as written, and hides every literal token, including an API key auth value.
- Moving a literal into the secret store changes only that line of the file.
- From `mcp:test`: a send with an OAuth token always asks; starting a PKCE login isn't possible; reads stay capped and redacted.
- `uv run poe check` passes and `ci.yml` stays under 5 minutes.

## 5. Tests

OAuth flows against the fake provider, the callback route, SigV4 vectors, the redaction fixes, the move-to-secret-store function, the self-port tests, dispatcher tests for every API action from each actor, and the new CLI commands.

## 6. Finish by

Open a PR titled `STL-12: OAuth 2.0, SigV4 and MCP` starting with `Closes #<this issue>`, and **don't merge it**. Log decisions in `docs/decisions.md` under STL-12 (libraries chosen and why, token naming and storage, the callback route, how literal secrets are found), update `docs/architecture/api-engine.md` and `docs/architecture/security.md`, set STL-12 to Done in `docs/roadmap.md`, and save this brief as `docs/handoffs/STL-12.md`. Run humanizer on the new docs.
