# Security

This page says what Stelle's approvals and local server protect against, and what they don't.

## Approvals stop an agent that only has Stelle's tools

An MCP client such as Claude Code reaches Stelle through `stelle mcp`. The bridge holds the MCP token, and the server treats every call made with it as `mcp:<client>`:

- Read actions run straight away.
- Write and network actions wait for your approval, unless you've allowed that class for the session.
- A network action whose arguments hold a `secret:` reference always waits, even with network allowed. Otherwise a client could send one of your passwords to a server it chose.
- Destructive actions always wait.
- The MCP token can't approve, reject, allow a class for the session or read the audit log. The server answers 403.
- Every MCP call goes into the audit log, whether it ran, waited or failed.

So an agent whose only tools are Stelle's can ask for a change, but only you can let it happen.

## Notebooks

An MCP client reads notebooks freely and changes them only through approvals.

- `data_propose_cell` adds or changes a SQL cell, a chart or prose. It is a write action. The approval shows the change to the file as a diff, worked out against the file as it is when you look. It can't add or change Python: if the file it would write has different Python cells, for example because prose holds a ```` ```python ```` fence that would become a cell, it's refused with `invalid_cell`.
- `data_run_notebook_cell` runs one SQL cell and the SQL cells that read it. It is a write action because it remakes the cell's view in the workspace database and refreshes cached outputs. The SQL itself can only read: a cell holds one statement, checked by the same parser guard as `data_query` and by DuckDB's own parser, and it runs in the read-only instance. The step that defines the view uses a read-write connection with file access switched off.
- `data_propose_python_cell` and `data_run_python_cell` are destructive actions, so they ask every time, whatever you've allowed for the session. A waiting run shows the code as it stands in the notebook, and approving runs the cell as it stands at that moment.

Python has its own actions because of the write allowance. If changing a Python cell were a write, a client could change one without asking while the allowance is on, and the code would run the next time you pressed Run all.

An MCP client can't edit the open copy of a notebook, save it, or create, rename or delete notebooks. Those routes take the UI and CLI tokens only. It also can't run cells while the UI holds unsaved edits, because what would run isn't what's in the file it read.

### What a Python cell can reach

A Python cell runs in a separate process, one per notebook, as your user. It is not a sandbox. The code can do what you can do:

- read and write any file you can, including the workspace, `.stelle/` and its token files;
- use the network;
- start other programs;
- read your keychain, as any program you run can.

What Stelle keeps from it:

- The process doesn't get the workspace database. `stelle.sql` goes through the server, which runs one read-only statement the same way `data_query` does, both guards included.
- `STELLE_SECRET_*` variables and `STELLE_SECRETS_PASSPHRASE` are taken out of its environment. Secrets the server has resolved stay in the server's memory.
- It gets no token. It talks to the server over a pipe that only answers `stelle.sql` and `stelle.cell`.

So treat a Python cell like a script and read it before you run it. The two Python actions always ask for that reason, and their approvals show the code.

### What a notebook can make the browser do

Opening a notebook someone else wrote shouldn't run anything or call anywhere.

- Prose is rendered by micromark, which escapes raw HTML and drops `javascript:` and `data:` links. Images are replaced by their alt text, so no image is fetched. Links open in a new tab with `noopener noreferrer`.
- Chart specs run through Vega's expression interpreter, not `eval`, with a loader that refuses every address. A spec can't load data or images from a URL or link out, and vega-embed's menu, which can post a spec to the online editor, is off.
- Outputs are never in the file, so a notebook can't carry a result that looks like it came from your data.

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

Every request needs one of them. Without one the server answers 401. A request body over 64 MB is refused with 413 once the token has been checked.

`.stelle/` itself is mode 0700 on Linux and macOS. On Windows the folder and the token files each get an access list with one entry, full control for you, that inherits nothing from the folder above.

The server refuses any request whose `Host` isn't `127.0.0.1:<port>` or `localhost:<port>`, so a website that points its own domain at 127.0.0.1 (DNS rebinding) gets 403. It also refuses any request with an `Origin` other than its own, so a page in another tab can't call it. The `SameSite=Strict` cookie isn't sent with requests from other sites in the first place.

`stelle serve` opens the browser with a one-time sign-in link, described below, not the UI token. With `--no-browser` at a terminal it prints a link with the UI token instead. That token is swapped for the cookie on the first request and dropped from the address bar. It stays valid until the server stops, so you can open the printed link again. The access log is off, so neither token nor code is written to the server's output. A server started in the background by `stelle mcp` doesn't print a link at all.

### One-time sign-in links

`stelle open`, and `stelle serve` when it opens the browser, ask the running server for a sign-in link with the CLI token (`POST /api/session/ui-link`). The link carries a random one-time code, not the UI token. The server keeps the code in memory for five minutes. The first request with it gets the UI cookie and a small page that moves on to `/`, which drops the code from the address bar. It's a page rather than a redirect because the sign-in starts from a local file, so the browser treats a redirect as coming from another site and doesn't send the `SameSite=Strict` cookie with it. After that first request, or after five minutes, the code is refused with 401 and the page says to run `stelle open` again.

The link isn't passed to the browser on its command line, where other programs on the machine can read it. Stelle writes a page holding the link to `.stelle/ui/open.html`, readable by you only, and opens that file. With `--no-browser`, or when no browser opens, `stelle open` prints the link instead.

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
| `POST /api/data/notebooks`, `DELETE /api/data/notebooks/{name}`, `POST /api/data/notebooks/{name}/rename` | Yes | Yes | 403 |
| `POST /api/data/notebooks/{name}/edit`, `/save`, `/resolve`, `/discard`, `/draft`, `/cancel` and `/close` | Yes | Yes | 403 |
| `GET /api/data/notebooks/{name}/outputs/{key}/pages`, `POST /api/data/notebooks/proposal-diff` | Yes | Yes | 403 |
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

- results returned to the UI, the CLI and MCP clients, including notebook cells and diffs sent by the notebook routes;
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
