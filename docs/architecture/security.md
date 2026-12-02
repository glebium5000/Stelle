# Security

This page says what Stelle's approvals and local server protect against, and what they don't.

## Approvals stop an agent that only has Stelle's tools

An MCP client such as Claude Code reaches Stelle through `stelle mcp`. The bridge holds the MCP token, and the server treats every call made with it as `mcp:<client>`:

- Read actions run straight away.
- Write and network actions wait for your approval, unless you've allowed that class for the session.
- Destructive actions always wait.
- The MCP token can't approve, reject, allow a class for the session or read the audit log. The server answers 403.
- Every MCP call goes into the audit log, whether it ran, waited or failed.

So an agent whose only tools are Stelle's can ask for a change, but only you can let it happen.

## They don't stop an agent that can run shell commands as you

Approvals aren't a sandbox. An agent that can also run shell commands as your user, such as Claude Code with its Bash tool, can do anything you can. For example, it can:

- read `.stelle/cli.json` and call the server with the CLI token, which acts as you;
- run `stelle approvals approve` in a pseudo-terminal. The command refuses piped input, but tools like `script` give it a terminal;
- read `.stelle/` directly: approval files, the audit log, `server.json`;
- read your secrets through the keychain, environment variables or the secrets file and its passphrase;
- edit the audit log. `stelle audit verify` catches changed, removed or reordered lines, but an agent with your permissions can rewrite the whole chain and `head.json` to match.

If you want approvals to hold, don't give the agent a shell, or keep its shell away from `stelle` and `.stelle/` with Claude Code's permission settings. A deny list in a general-purpose shell is easy to get around, so treat it as a guard against mistakes, not against an agent working against you.

## The local server

`stelle serve` listens on 127.0.0.1 only. Each launch makes three random tokens:

| Token | Where it lives | Acts as |
| --- | --- | --- |
| UI | The URL the browser opens, then an `HttpOnly`, `SameSite=Strict` cookie | `ui` |
| CLI | `.stelle/cli.json`, mode 0600 | `cli` |
| MCP | `.stelle/server.json`, mode 0600 | `mcp:<client>` |

Every request needs one of them. Without one the server answers 401.

The server refuses any request whose `Host` isn't `127.0.0.1:<port>` or `localhost:<port>`, so a website that points its own domain at 127.0.0.1 (DNS rebinding) gets 403. It also refuses any request with an `Origin` other than its own, so a page in another tab can't call it. The `SameSite=Strict` cookie isn't sent with requests from other sites in the first place.

The UI token is swapped for the cookie on the first request and dropped from the address bar. It stays valid until the server stops, so you can open the printed link again. The access log is off, so the token isn't written to the server's output. A server started in the background by `stelle mcp` doesn't print the link at all.

### One-time sign-in links

`stelle open` asks the running server for a sign-in link with the CLI token (`POST /api/session/ui-link`). The link carries a random one-time code, not the UI token. The server keeps the code in memory for five minutes. The first request with it gets the UI cookie and a redirect that drops the code from the address bar; after that, or after five minutes, the code is refused with 401 and the page says to run `stelle open` again. With `--no-browser`, or when no browser opens, the command prints the link instead.

### What each token can call

| Route | UI | CLI | MCP |
| --- | --- | --- | --- |
| `GET /api/health`, `GET /api/tools` | Yes | Yes | Yes |
| `POST /api/actions/{name}` | Runs | Runs | Read runs; write and network wait for approval unless allowed; destructive always waits |
| `GET /api/approvals/{id}` | Yes | Yes | Yes |
| `GET /api/approvals`, `POST /api/approvals/{id}/approve` and `/reject` | Yes | Yes | 403 |
| `GET`, `POST` and `DELETE /api/allowances` | Yes | Yes | 403 |
| `GET /api/audit`, `GET /api/audit/entries`, `GET /api/audit/verify` | Yes | Yes | 403 |
| `GET /api/data/results/{id}/pages` | Yes | Yes | 403 |
| `GET /api/workspace/files`, `GET` and `PUT /api/workspace/editor-tabs` | Yes | 403 | 403 |
| `GET /api/secrets`, `PUT /api/secrets/{name}` | Yes | 403 | 403 |
| `POST /api/session/ui-link`, `POST /api/server/stop` | 403 | Yes | 403 |

The UI and CLI act as you, so they can do the same things, except where a route only makes sense for one of them. The server tests check each row against all three tokens.

### The secrets route

The database dialog in the UI saves a typed password with `PUT /api/secrets/{name}`. The value goes straight into the workspace's secret store and the response holds only the reference, `secret:<name>`. The dialog then sends that reference to `data_attach_database`, so the password never appears in an action call, the approval queue or the audit log. `GET /api/secrets` lists the names, never the values. Both routes take the UI token only. A workspace on the `env` backend can't save secrets this way, since that store is read-only.

### Cookies and ports

Browsers don't separate cookies by port. Any other program serving pages on 127.0.0.1 that your browser visits receives the cookie, and with it the UI token. The cookie's name includes the port, so two Stelle servers don't overwrite each other's.

Other user accounts on the same machine can connect to 127.0.0.1, but without a token they get 401. The token files are readable by you only.

## Secrets

Secrets are stored in the OS keychain, environment variables or an encrypted file, and referred to as `secret:<name>`. The core resolves a reference only when an action uses it. Before anything leaves the core, the redactor replaces each resolved value with its reference, and values under keys such as `password`, `token` or `api_key` with `[redacted]`. That covers:

- results returned to the UI, the CLI and MCP clients;
- error messages;
- the audit log and approval files;
- the server's log.

Tests run calls that leak a known secret on purpose and check that it appears in none of these.

When an MCP client passes a password as plain text, the approval file keeps `[redacted]` and the real value stays in the server's memory. If the server restarts before you approve, approving fails with `approval_expired` and the client has to ask again, using `secret:<name>`.

Unexpected errors reach clients as `internal_error` with a fixed message. The server's log gets the scrubbed message, without a traceback, since a traceback can hold values.

`stelle secrets set` reads the value from a hidden prompt or stdin, never from an argument, because arguments end up in shell history and process lists.

## What Stelle can't protect against

- Malware or another person using your user account.
- A browser extension with access to 127.0.0.1 pages.
- Someone who can read your memory or your disk while the secrets file is unlocked.
