# Decisions

Newest first. Each entry names the task it came from.

## STL-13, 8 Dec 2026

The API view in the UI, the tree and environment actions it needs, and three items carried over from the STL-10 and STL-12 reviews.

- The response pane sits below the editor by default, with a toggle to put it beside. The choice, the open tabs and each collection's environment are kept in the browser's local storage. (Gleb)
- Claude can create, rename, move, duplicate and delete requests and folders through MCP, each with approval. Deleting is destructive; the rest are writes. (Gleb)
- Order lives in `folder.yaml`, or in `collection.yaml` for the top level. Reordering writes only that file.
- Host lists and secret values are set through UI-only routes: `PUT /api/secret-hosts/<name>` and the existing `PUT /api/secrets/<name>`. MCP gets 403 from both, and neither is an action.
- `api_list_cookies` returns names, domains, paths, flags and expiry. Never values, from any caller.
- "Get token" for the client credentials grant is a UI-only route, `POST /api/oauth/tokens`, calling `ApiEngine.fetch_token`. It always fetches a new token.
- Files to import are uploaded to `imports/` in the workspace, up to 20 MB, then imported by path. The browser can't hand the server a path from the user's Downloads folder.
- Bodies over the history limit download whole from `GET /api/sends/<id>/body`, as an attachment with `nosniff`, so a saved HTML body never renders.
- HTML bodies show as source only. Images show from the base64 the user already gets. Binary shows as hex, up to 64 KB.
- JSONPath is a small subset: `$`, child and index access, slices, wildcards, `..` and `[?(@.k op v)]`. It's written for the view, so there's no new dependency, and it never evaluates the expression as code.
- The method is free text with the standard methods suggested, so custom methods like PURGE work. The server checks it's one word.
- `{{variables}}` in the URL are coloured by a styled copy under a transparent input. Hovering a variable in the strip under the URL says where its value comes from and shows it, unless it's a secret or refers to one.
- Error codes ending in `_not_found` now map to 404. (STL-10 review)
- `[api] oauth_redirect_port` fixes the port for providers that need an exact redirect address. Unset, loopback with any port stays the default. (STL-12 review)
- Written-out credentials show masked, with "Move to secret store" calling the same core function as `stelle api secrets move`. The request must be saved first, since the move changes the file. (STL-12 review)
- The e2e helper can start a workspace with the encrypted file backend, so the PKCE test can store its token. The other specs keep the env backend.
- Not run: the Playwright specs in Firefox. Its browser can't be downloaded in the session's sandbox. All 44 Chromium e2e tests pass.

## STL-17 review, 8 Dec 2026

- Gleb ran `tests/mcp/test_bridge.py` and `tests/server/test_data_tools.py` on Windows 11: 11 passed, including the bridge test and the explain test.
- Merged by rebase.
- Not yet run on Windows: the full suite with Developer Mode off, to see the symlink tests skip.
- Open: a Windows job in `e2e.yml`, on manual runs and release tags only.

## STL-17, 8 Dec 2026

Fixes from the first full test on Windows 11, run by hand with Claude Code as the MCP client.

- Explain runs in child processes, up to two, started with `python -I -m stelle.data.explain_process` like the spreadsheet reader. sqlglot holds the interpreter lock, so on a thread a slow statement stalled every other request: the health check took 1.1 to 1.5 seconds on Windows. A child is ended when the time limit passes and a new one starts on the next explain. A child that answers is reused.
- The time limit covers waiting for a free child and the work, not a new child's start-up. A cold start can take a second or two on Windows.
- The child stops itself two seconds after the limit, as a backstop for a parent that has gone. The parent normally ends it first, so a time-out always means the child is replaced.
- The catalog and the answer cross as JSON, not pickle.
- The bridge starts its server with `CREATE_BREAKAWAY_FROM_JOB` on Windows. The Python MCP SDK's client runs the bridge in a job that ends every process in it on close and doesn't allow breaking away, so there the call fails with access denied and the bridge starts the server without it, noting that in `server.log`. Claude Code doesn't use such a job, which is why the server survived the manual test. Not tested on Windows from this session: Gleb to rerun `tests/mcp/test_bridge.py` there.
- `test_bridge_end_to_end` allows the server to stop with the SDK's client on Windows, and still checks the rest: approving from the CLI without a server, and a second bridge reading the approved status.
- Symlink tests go through `tests/links.py`, which skips with a reason naming Developer Mode when the OS refuses.
- The app shell's minimum width is 1024px, down from 1280px. At 1232px the page scrolled sideways and the Run button sat past the edge. Data, Notebooks, Approvals and Audit checked at 1024px with nothing past the edge.
- The editor tab strip hides its scrollbar and clips vertically. The active tab's -1px margin made it overflow by a pixel, which Windows draws as scrollbars with arrow buttons. Tabs past the edge scroll with the wheel, and the active one scrolls into view.
- An unavailable source's reason shows under the sources tree, not only in a tooltip.
- `stelle status` reports the server's address, process and start time, and whether it answers. Exit code 1 when it isn't running or answering, so scripts can use it.
- `stelle audit show` prints the approval id after the decision.
- The 401 message names `stelle open`, and the UI-not-built page says to run `pnpm -C ui install` first.
- Open: a Windows job in `e2e.yml`, on manual runs and release tags only. Gleb to decide.

## STL-11, STL-12 and STL-15 review, 3 Dec 2026

Merged together. STL-12's test of every API action from each actor didn't know STL-11's three actions, so they were added to it.

### STL-12

- OAuth redirect port: STL-13 adds an optional fixed port setting for providers that need an exact registered address. Loopback with any port stays the default.
- A token fetched for an MCP send gets only the token URL's host: accepted.
- Written-out credentials hidden in history for every caller: accepted.
- Token URLs over plain `http`: refuse them except on loopback. STL-14.
- The UI and CLI get written-out values as they are, and STL-13 masks them in the editor using `written_out`: accepted.

### STL-11

- `api_import_preview` and `creates`: accepted. Masking curl commands during validation: accepted.
- No `-L` imports as `follow_redirects: false`; collection and folder headers copied into each request: accepted.
- `RequestSettings` writing `timeout_seconds: null`: fix in STL-14.
- The API docs' Import and export section had demoted Sending's Settings heading. It's now its own section before History.

### STL-15

- Optional slots guessed only by name, no `stelle data charts save`, saved templates without prep or options, gallery edits through the route like typing, dates as local time: accepted.
- Ranking: accepted for now. STL-16 fixes `anomaly_bands`: its rolling window includes the current point, so a spike widens the band for the next two weeks and hides anything there. Use the window before the point, and look at a median-based band.
- STL-16 also lets a saved template keep the SQL cell behind its chart as its prep.
- Rounded bar ends: drop the rounding from the chart config in STL-16 rather than turning it off per template.
- Up and down stay blue and orange. They're safe for colour blindness, which red and green aren't.
- The gallery goes into the v0.2.0 notes.
- CI time: with all three merged, local checks take 3 minutes 45 seconds. STL-14 tries pytest-xdist (MIT) if CI on GitHub goes past 4 and a half minutes.

## STL-15, 3 Dec 2026

### Dependencies and checks

- No new dependencies. Templates are read with PyYAML, which the `data` extra already had, through `safe_load`. Charts are Vega-Lite, as before.
- Context7 wasn't available in this session. APIs were checked against the installed packages and their type declarations, and by running them: Vega-Lite 6.5's compile and its logger, Vega 6's `View`, `toSVG` and the expression interpreter, vega-embed 7.4's options, Pydantic's validators and PyYAML's dumper.
- `uv run poe check` passes in about four and a half minutes here: 1,598 Python tests (4 skipped, 4 slow ones left out), 223 Vitest tests and the licence check over 392 packages. `ci.yml` is unchanged.
- CI takes 3 minutes 54 seconds with this, against about 3 minutes on `main`. The first push took 4 minutes 32 seconds, 56 of them in the chart tests in Python. They now make the fixtures once per run, read each fixture's columns once and call the routes in a loop, and add about 30 seconds. STL-11 and STL-12 add tests too, so with all three merged CI will be near four and a half minutes. Gleb to decide whether to run pytest in parallel before the next data task.
- The Playwright flow passes in Chromium here. Firefox isn't installed in this session, so the manual E2E workflow has to cover it. The screenshots it takes are in `docs/screenshots/stl-15/`: the gallery in light, dark, with Show all and at 1280px, the picked view, the save dialog, and every template in light and dark. All 36 were looked at.

### Template format

- One YAML file per template, named after its id: who it is, slots, options, an optional SQL prep and a Vega-Lite spec. `docs/architecture/chart-templates.md` has the fields.
- The spec and the prep name slots as `{{slot}}`. Real columns go in when the template is applied. In the spec, `{{slot|field}}` is the column as a Vega-Lite field and `{{slot|datum}}` as an expression reads it. Filling in is plain substitution on strings. There is no template language, so a template can't loop or branch.
- An optional slot left empty takes the object that names it out of the spec: a colour channel, a layer, a tooltip. In the prep it becomes `NULL`. Loading checks that a mark or layer is left when only the required slots are filled.
- Options are whole numbers, numbers with bounds, or a choice from a list of words. Their values go into SQL as text, so a choice is limited to letters, digits and underscores and a number is checked against its bounds first.
- The prep is one SELECT that reads `{{source}}`. It goes through the read-only guard on load with stand-in columns, and again when it is filled in for a real cell.
- Four fixed groups: `fraud`, `product`, `finance`, `general`. Your own templates pick one of them and also show under Yours.
- A template names no colours or fonts. The chart component's config gives every spec the six series colours, the heatmap ramp and the app's text tokens, so templates follow the theme and stay within colours checked for colour blindness. Up and down, increase and decrease, are the first two series colours, blue and orange, not green and red.
- A broken built-in template raises. A broken template of yours is skipped and reported with its path and the reason.
- A file of yours with the id of a template already loaded is skipped and reported. Yours can't replace a built-in template.

### Matching

- Rules on types, names and cached distinct counts, in `matching.py`. The same columns always give the same answer.
- A column's type has to fit the slot's kind. After that the name decides: each slot lists words a fitting column's name tends to hold.
- A column named like an id (`account_id`, `order_no`) scores down for amounts and categories and up for id slots. A whole number without such a name is a weak id.
- Distinct counts come from profiles already cached for the tables the cell reads. Nothing is profiled to rank templates, so opening the gallery costs no query.
- Each column goes to one slot. If the best pairs leave a required slot empty and another arrangement fills it, the other arrangement wins.
- An optional slot is guessed only when a column's name fits it. A wrong colour or order column changes the chart without anyone picking it, and an empty one is easy to fill in the gallery. Gleb to confirm.
- A template with a prep step isn't offered for a Python cell, since SQL cells can't read Python cells. The candlestick, which has none, is.
- Ranking is the average score of the required slots plus a little for each optional slot filled. On the 15 fixtures, a template comes first for its own fixture 11 times, second twice (`sources_sinks`, `running_balance`), third once (`stacked_area`) and sixth once (`anomaly_bands`, behind charts that also want a date and a number).
- Each guess also lists every column whose type fits the slot, best first. The gallery's column pickers use it. MCP clients don't get it, to keep the listing small.

### Applying

- Applying adds a `vega-lite` cell and, when the template has a prep, a SQL cell before it called `<chart>_data`. Both go right after the charted cell. Nothing in the file refers to the template.
- A new id never matches a table a SQL cell in the notebook reads. A cell called `waterfall` would take the place of a table called `waterfall` in every cell after it.
- `data_apply_chart_template` writes the file, like `data_propose_cell`, and doesn't run anything. It can't add or change a Python cell.
- In the web UI, Add to notebook puts the cells into the open copy through a route and runs the new SQL cell. It's an edit like typing, so it's saved when you save and isn't in the audit log. This is the same open question as STL-07's notebook routes.
- Previews run the prep over the cell's first 5,000 cached rows in a DuckDB that holds only those rows, with file and network access off. A thumbnail uses 400 rows. The gallery says when a preview is drawn from part of the result.

### Where your templates live

- The workspace's `charts/templates/`, so they travel with the workspace and can go in git.
- Your config folder's `charts/templates/`, so every workspace sees them: `STELLE_CONFIG_DIR`, or `%APPDATA%\Stelle`, `~/Library/Application Support/Stelle`, `$XDG_CONFIG_HOME/stelle` or `~/.config/stelle`. `core/workspace.py` gained `user_config_dir()` for this. Nothing else uses it yet.
- `data_save_chart_template` only ever writes to the workspace. The config folder is reached through `POST /api/data/charts/save`, which refuses the MCP token. An agent with only Stelle's tools can't put a file outside the workspace.
- The brief lets the CLI save there too. The route takes the CLI token, but there's no `stelle data charts save` command, since the brief's CLI is `list` only. Gleb to decide whether to add one.
- A saved template has slots but no prep and no options: it is the chart's spec with columns swapped for slots. Saving the SQL cell behind a chart as its prep is left for later.
- The column's own name becomes the slot's first name to look for, so a table with the same column names matches straight away.
- A save from the web UI is audited as `chart_template_save` when `log_ui_and_cli` is on, with the file's hash.
- Saving over your own template needs `replace`. The save dialog and the approvals screen say when a save replaces a file.

### MCP and approvals

- Three actions: `data_list_chart_templates` (read), `data_apply_chart_template` and `data_save_chart_template` (both write).
- The approvals screen shows what a waiting apply would add as a diff of the file, and the template file a waiting save would write. Both come from routes that work it out when you look, as STL-07's proposal diff does, since `core/approvals.py` was off limits.
- For MCP clients the listing leaves out notes, the words slots look for and the per-slot column lists, and stays under 20,000 characters.
- Four new error codes in `core/errors.py`: `chart_template_not_found` (404), `chart_template_exists` (409), `invalid_chart_template` and `chart_template_mismatch`.

### UI

- The gallery is a dialog over the notebook: tabs for All, the four groups and Yours, a search box, a Show all switch, and a grid of tiles with live thumbnails. A thumbnail is drawn the first time its tile comes near the visible part of the grid.
- The chart component gained a thumbnail mode: one view at an exact size, no legend, no tooltip, and axis labels that would collide dropped.
- Picking a tile shows the preview beside a column picker per slot and the options. A picker holds only columns whose type fits.
- The old chart form is unchanged.
- Dates and timestamps now reach every chart as local time (`2026-01-05T00:00:00`). A bare `2026-01-05` is read by the browser as midnight UTC, so west of Greenwich a time axis showed the day before. This changes charts made with the form too.
- Found on the way: the chart config's rounded bar ends (`cornerRadiusEnd`) collapse stacked bars on a binned axis to nothing. `round_amounts`, the one template that stacks on bins, turns it off for itself. A hand-written spec could still hit it. Gleb to decide whether to drop the rounding.

### Other changes outside the charts package

- `NotebookManager.write_file` holds the write-and-refresh that `data_propose_cell` did inline, so applying a template shares it.
- `Engine.cached_profile` returns a table's cached profile without running anything.
- `tests/conftest.py` gives every test its own config folder, so no test reads or writes the real one.
- `.gitattributes` keeps the chart fixtures at LF line endings, because a test compares them byte for byte with what the seed writes.
- `scripts/make_fixtures.py charts` writes the 15 fixtures and the render cases the Vitest test draws.
- The README and the changelog aren't changed, apart from the README's count of tools. Gleb to decide whether the gallery goes into the 0.2.0 notes.

## STL-11, 3 Dec 2026

### Dependencies and checks

- No new runtime dependency. The importers, the curl parser and every code generator are written here with the standard library and ruamel.yaml, which STL-10 added.
- requests 2.34 (Apache-2.0) is a dev dependency, so the tests can run the requests export against the test server. It brings charset-normalizer 3.5 (MIT) and urllib3 2.8 (MIT); idna and certifi were already there. Licence checked in the requests repository's LICENSE file and on each package's PyPI page.
- Context7 wasn't available in this session, and the Bruno and Insomnia documentation sites didn't resolve from it. The formats were checked against each tool's own source on GitHub: Bruno's `bruno-lang` grammar and Insomnia's v4 and v5 importers. Postman v2.1 and OpenAPI 3.0 and 3.1 were checked against their published schemas.
- Insomnia's `addTo` values for API key auth (`header`, `queryParams`, `cookie`) come from its source and aren't in its documentation. A value Stelle doesn't know is reported and the request gets no auth.

### Actions

- There are three actions: `api_import` (write), `api_import_preview` (read) and `api_export_code` (read). The brief names two. The preview exists because an approval's summary only sees the call's arguments and can't read the source file, the same reason STL-10 added `api_request_diff`.
- An MCP client previews, then passes the preview's `requests` as `creates`. The approval lists them. When the approved import runs, it works the plan out again, and if it would create anything else it stops with `import_changed` and writes nothing.
- A curl command can hold a token, and the arguments go into the approval and the audit log. The input model replaces the command with a masked copy, credentials as references, before anything stores it. Notes about the command, such as unknown options, travel in a hidden field beside it. A command that can't be read doesn't fail during validation, where the error would quote it; the action fails when it runs.
- From MCP, `api_import` reads only inside the workspace or a folder in `[api] allowed_folders`, never `.stelle/`, with the same checks as body files. The user's own calls read from anywhere.
- Two new error codes: `import_failed` and `import_changed`.

### What every import does

- One import is one collection: a new one named after the source, or an existing one with `into`.
- A request whose file is already there is skipped and reported, never overwritten. Into an existing collection, the collection's own base URL, auth, variables and settings stay, and the report says what of the source's was left out.
- Names become file names: lower case, ASCII, hyphens, at most 60 characters, numbered when two siblings would clash. Order is kept with `order` in the collection or folder file when it isn't alphabetical.
- Files over 20 MB, more than 5,000 requests, or folders nested more than 10 deep are refused or flattened, and the report says so. JSON and YAML are read with no object construction. YAML is composed, then converted with limits on nodes, depth and aliases, so an alias bomb fails instead of filling memory.
- Errors name the file and the place, such as `item[2].request.url` or a line and column, and never quote the content. YAML errors give the line and column only, since ruamel's message can quote the text it stopped at.

### Credentials

- Spotted by place and by name: the token of bearer auth, the password of basic and digest auth, an API key's value; the value of `Authorization`, `Proxy-Authorization` and `Cookie` headers and of any header the core's redactor treats as secret; query parameters, form fields, multipart text parts and JSON keys with a secret-looking name (the redactor's list, plus `key`, `apikey`, `access_key`, `sig` and `signature`); variables with such a name or that the source marks as secret (Postman's `secret` type, Bruno's `vars:secret`); and a password in a URL, which moves to basic auth.
- A value that's a template, like `{{token}}`, isn't a credential. The variable it names is checked where it's defined.
- Each becomes `{{secret:<collection>_<kind>}}`, such as `bookshop_api_token` or `bookshop_api_x_api_key`. The same value used twice gets one name. A scheme word stays in front: `Bearer {{secret:...}}`.
- The report lists each secret with where it was found and the hosts its requests go to, from every environment's `base_url`, so the person can store it and set its hosts. The value is only in memory for the length of the import.
- JSON bodies are changed as text, so a body that's only JSON once its variables are filled in is covered, and its layout stays.
- The whole `Cookie` header becomes one secret, not each cookie.

### Postman

- v2.1 only. v2.0 and older are refused with a message to export again as v2.1.
- Folders become folders; folder auth, variables and settings come with them. Request auth `inherit` or none written stays inherited; `noauth` is `none`.
- Bodies: raw (JSON when the language or content type says so, otherwise text with its content type), urlencoded, formdata with files, file (binary, with the `Content-Type` header as its type), graphql.
- `:name` path variables become `{{name}}` with the value as a request variable. `{{$guid}}` and `{{$randomUUID}}` become `{{$uuid}}`; other dynamic values are reported.
- Environment files come with `--env-file`, or on their own into a collection with `into`.
- Skipped and reported: scripts, saved example responses, turned-off variables, and OAuth 2.0 and AWS Signature auth until STL-12. Other auth types are reported and the request gets none.

### Bruno

- A parser for `.bru` written here, from the `bruno-lang` grammar: blocks at the start of a line, `key: value` entries split at the first colon, `~` for turned off, quoted keys, `'''` multi-line values, text blocks with their two-space indent taken off.
- The folder must hold `bruno.json`. The collection's name comes from it. `collection.bru` gives the collection's headers, auth and variables. Headers are copied into each request, since Stelle has no collection headers.
- Requests are ordered by `meta.seq`, folders before requests. `type: graphql` and `type: http` come in; other types are reported.
- `params:query` replaces the URL's own query; `params:path` gives `:name` its value. `settings` gives timeout, redirects and max redirects.
- Environments come from `environments/*.bru`. Variables listed in `vars:secret` become references.
- Skipped and reported: scripts, tests, assertions, post-response variables, `process.env` references, and OAuth 2.0 and AWS auth. File paths are kept as Bruno wrote them, relative to the Bruno folder, and the report says to copy the files.

### Insomnia

- v4 JSON (`__export_format: 4`) and v5 YAML (`type: collection.insomnia.rest/5.0`).
- Request groups are folders, in Insomnia's order. Several workspaces in one export become top-level folders.
- The base environment holds the collection's variables; each sub-environment is an environment. Nested values are flattened with dots, so `admin.password`.
- `{{ _.name }}` becomes `{{name}}`. `{% %}` tags, which come from Insomnia and its plugins, are left as text and reported.
- In v5, folder headers are copied into each request.
- Bearer auth with a prefix other than `Bearer` becomes an `Authorization` header. Auth marked `disabled` is none.
- Skipped and reported: gRPC, WebSocket and Socket.IO requests, tests, scripts, cookie jars that hold cookies, and OAuth 2.0 and AWS IAM auth until STL-12.

### OpenAPI

- 3.0 and 3.1, JSON or YAML. Swagger 2.0 is refused with a message to convert it.
- One request per operation, in folders by tag, in the order of `tags` and then as found. Untagged operations sit at the top.
- Named by `summary`, then `operationId`, then `METHOD /path`; the file is named by `operationId` when there is one.
- Path parameters become `{{name}}` in the URL. Path, query and header parameters become request variables with their example. A query or header parameter that isn't required is written turned off. Cookie parameters are reported.
- The body is the first example, else built from the schema: examples, defaults, enums, `allOf`, `oneOf` and `anyOf`, eight levels deep, with a schema that refers to itself stopping at `null`. JSON is preferred, then form, multipart and plain text. A multipart file points at a placeholder under `files/`, and the report says so.
- `servers` become environments with `base_url`, server variables taking their defaults, and the first is the collection's base URL.
- Security: HTTP bearer, basic and digest, and API keys in a header or the query, with the secret named after the scheme. OAuth 2.0 and OpenID Connect are reported until STL-12. The operation's security wins over the file's.
- `$ref`s inside the file are followed. A loop fails with `import_failed` naming the chain. A `$ref` to another file or URL is reported and the part is left out.
- Webhooks and callbacks are reported.

### curl

- One command. Text after a pipe, `;`, `&&` or a redirect is ignored and reported.
- bash quoting: single quotes, double quotes with `\` before `$`, `` ` ``, `"`, `\` and a newline, `$'...'` with C escapes, backslash outside quotes, line continuations and `#` comments. Nothing is expanded: `$HOME` stays as text.
- Windows cmd quoting is used when the command has `^"`, a caret at a line end, or `curl.exe`. Carets come out first, outside double quotes only, the way cmd does it, and then the words are split by the rules Windows programs use for their arguments.
- Options: `-X`, `-H`, `-d`, `--data-raw`, `--data-binary`, `--data-urlencode`, `--json`, `-F`, `--form-string`, `-u`, `--digest`, `--oauth2-bearer`, `-b`, `-G`, `-I`, `-L`, `--max-redirs`, `-k`, `--http2`, `-m`, `-A`, `-e`, and `--compressed` (Stelle always asks for compressed responses). Short options can be grouped. Options that change nothing about the request, like `-s` and `-v`, are dropped quietly. Others are reported with whether a value was taken with them.
- With no `-L`, the request doesn't follow redirects, because curl doesn't.
- The body type comes from the data and `Content-Type`: JSON, form when every piece is `name=value`, binary for `--data-binary @file`, text otherwise. `-d @file` reads nothing and is reported.
- A single `Authorization: Bearer` or `Basic` header becomes auth.

### Export

- Built from the same plan a send uses, so headers, auth, query and body come out in the order Stelle sends them, with the chosen environment's variables filled in.
- Secrets are never resolved. curl keeps `{{secret:name}}`. Code reads each one from `STELLE_SECRET_<NAME>`, the variable the env secret store reads, with a comment saying which.
- For an MCP client, a credential written out in the request file, rather than kept in the secret store, comes out as `[redacted]`. The user's own calls get the file as it is.
- Body files are written as paths relative to the workspace, and the notes say to run the code from there.
- curl for bash: words in single quotes, `'` written as `'\''`, and words made only of letters, digits and `_./:=@,+-` left bare. `-X` only when the method isn't what curl would pick. `--globoff` when the URL has brackets or braces.
- curl for PowerShell: `curl.exe`, so PowerShell's own `curl` alias doesn't take it, words in single quotes with `'` doubled, words starting with `@` always quoted, lines joined with a backtick. JSON needs PowerShell 7.3 or later, which passes quotes inside arguments through, and the notes say so.
- Python: httpx with a `Client` that carries redirects, timeout and TLS; requests with a `Session`. fetch: an ES module for Node 20 or later. Go: one `main` with only the imports it uses.
- What a library can't do is a comment in the code: digest auth in fetch and Go, TLS checks in fetch, HTTP/2 in requests.

### Found along the way

- `RequestSettings` writes `timeout_seconds: null` whenever any other setting is set, because its field serializer stops `exclude_defaults` from leaving the field out. The file still reads back the same. It's in the STL-10 model, which this task doesn't touch, so it's left for a follow-up.

## STL-12, 3 Dec 2026

### Dependencies and checks

- Authlib 1.9.11 (BSD-3-Clause) in the `api` extra, for OAuth 2.0. It brings joserfc 1.8.0 (BSD-3-Clause); cryptography was already a dependency. Licences checked on each project's PyPI page.
- Stelle uses Authlib's protocol helpers only: building the sign-in address, the token request body, the S256 code challenge and the token's expiry. Its httpx client isn't used. That client now prefers a separate `httpx2` package and warns with plain httpx, and Stelle needs its own client anyway, for host lists, the own-server check, quiet logging and its TLS settings.
- Context7 wasn't available in this session. APIs were checked against the installed packages: Authlib's `prepare_grant_uri`, `prepare_token_request`, `create_s256_code_challenge` and `OAuth2Token`, and httpx's request building. Authlib ships no type information, so `oauth.py` turns off pyright's unknown-type checks for its calls.

### SigV4

- Stelle has its own signer, `sigv4.py`, about 200 lines with no dependencies. Compared: botocore 1.44.18 (Apache-2.0) is a 17 MB wheel and brings jmespath, python-dateutil and urllib3. requests-aws4auth 1.4.0 (MIT) is 25 KB but needs requests (Apache-2.0) with charset-normalizer, idna, urllib3 and certifi, and signs `requests` objects, not httpx ones.
- Tested against AWS's SigV4 test suite: 34 cases in `tests/api/fixtures/sigv4/`, copied unchanged from botocore 1.44.18's source distribution (`tests/unit/auth/aws4_testsuite`, which came from awslabs/aws-c-auth), with its Apache-2.0 `LICENSE` and `NOTICE`. `SOURCE.md` there records this. All 34 pass, including the four botocore's own test skips.
- The signature is made in the engine's request builder, after variables and after redirect handling has set the headers, for every hop. A redirect to another origin isn't signed.
- Signed headers: everything but `Authorization`, `User-Agent`, `Expect`, `Connection` and `X-Amzn-Trace-Id`, which proxies and the HTTP stack may change. The session token is signed.
- A signature is scrubbed from responses as well as hidden in the history. It can be replayed for a few minutes, and the leak test caught an echo server returning it.

### OAuth 2.0 tokens

- A token is stored as the secret `oauth-<collection>-<12 hex digits>`, the hash of the collection, grant, token and authorisation URLs, client id, sorted scopes and audience, with variables filled in. The client secret isn't in the hash, so changing it keeps the token. Requests with the same settings share a token, and a different token URL never does. The refresh token is `<name>-refresh`.
- `.stelle/api/oauth-tokens.json` keeps the metadata: collection, grant, token host, token type, scope, when it was got, when it expires and whether there's a refresh token. Never a token.
- Saving refuses a read-only store (`secret_store_read_only`) and a name already used by a secret that isn't a token (`secret_exists`).
- A token's host list starts with the token URL's host. The API's host is added when the UI or CLI caused the fetch, by a send or a sign-in. A fetch for an MCP client's send adds only the token host, since the client chose the request's URL. A later send by the user doesn't widen the list either; only `stelle api hosts set` does. The refresh token's list is the token host.
- A stored token is refreshed when it expires within 60 seconds. Client credentials with no refresh token get a new token. If the API answers 401 to a stored token, Stelle gets a new one and sends once more, with a warning on the result. A 401 to a fresh token is returned as it is.
- `uses` for an OAuth request is the token's name and the token-side secrets such as the client secret. The token's name has to be declared, so every MCP send with a token asks.
- Client authentication is HTTP Basic by default, as RFC 6749 section 2.3.1 prefers, or in the body with `client_auth: body`. Token URLs aren't redirected through, and need not be `https`.

### Sign-in and the callback route

- The redirect address is `http://127.0.0.1:<port>/oauth/callback` on the running server. `/oauth/callback` is exempt from Stelle's token check, because the provider's redirect carries none, and the SameSite=Strict cookie isn't sent on a cross-site navigation. The host and origin checks still apply.
- `state` is 32 random bytes and the PKCE verifier 48, both from `secrets.token_urlsafe`. A sign-in lasts ten minutes and its `state` is accepted once, compared in constant time. A forged, reused or late `state` is `oauth_state_invalid`. Up to 50 sign-ins are kept in memory, so a restarted server forgets them.
- Starting a sign-in is `ApiEngine.start_login`, which refuses actors other than `ui` and `cli` before reading anything. Routes: `POST /api/oauth/logins`, `GET /api/oauth/logins/{id}` and `GET /api/oauth/token-status`, all UI and CLI only. Starting one is audited as `api_oauth_login` when `log_ui_and_cli` is on.
- `stelle api auth login` needs the server running, opens the browser, prints the address if it can't, and polls once a second. `stelle api auth status` works without the server and, with no request, lists every token.

### Credentials written out in files

- Literals are found by place in the request model, not by key name: each auth type's secret fields, and header, query, form, multipart, variable and URL parameter rows whose name is `Authorization`, `Cookie`, `Proxy-Authorization` or one the core's redactor treats as secret. A value with any `{{...}}` in it isn't a literal, and neither is a scheme word on its own.
- The core redactor no longer hides a value that is only `{{...}}` references. `api_read_request` returns `{{secret:name}}` as written, and saves no longer rewrite it to `secret:name`, so a file keeps what you wrote.
- `api_read_request` lists literals in `written_out`, each a field path and a label. It isn't called `literal_secrets` because the redactor hides any key with "secret" in its name.
- Saving `[redacted]` back keeps the file's value for rows (by position and name, then name) and URL parameters, as well as plain keys.
- Literal credentials are now hidden in the history and the sent request for every caller, and scrubbed from responses. STL-10 showed them to the UI and CLI there.
- Moving one: `move_to_secret_store` in `move.py`, UI and CLI only, audited as `api_move_secret`. It refuses a taken name, a read-only store and a field with no literal, and undoes the stored secret and its hosts if the file can't be saved. Routes and the CLI write the audit entry, as `stelle api hosts set` does.

### Other changes

- New error codes: `invalid_auth`, `oauth_token_failed`, `oauth_login_required`, `oauth_login_failed`, `oauth_state_invalid`, `login_not_found`, `secret_exists` and `literal_not_found`. The server's status table maps them, and the not-found ones are 404.
- `actions.py` and `cli/api.py` are shared with STL-11. Their changes are added blocks at the end, plus small edits: `api_read_request`'s body, the save and diff results, two docstrings and the `uses` line. In `server/app.py`: the callback exemption, the status entries and the router.
- `tests/api/server.py`'s `running()` takes an app factory, so the fake provider and Stelle's own server can run the same way.

## Chart gallery, 3 Dec 2026

- The data workbench gets a chart template library: around 30 to 40 templates grouped by use (fraud and AML, product and games, finance, general), rather than as many as possible.
- Templates are data files: a Vega-Lite spec with typed slots, optional SQL prep that aggregates in DuckDB, and options. Matching to columns is deterministic, with no AI.
- Two sessions. STL-15 builds the format, matching, gallery, saving your own, MCP tools and 15 plain Vega-Lite templates. STL-16 adds charts that need other libraries (network, Sankey, cohort, maps) and the rest.
- IDs STL-11 to STL-14 stay with the API client, so the gallery starts at STL-15. It runs alongside STL-11 and STL-12 and comes before STL-13, so two UI sessions don't overlap.

## STL-10 review, 3 Dec 2026

- Sends declare their secrets in `uses`, and an undeclared secret is refused. It fails closed and leaves the dispatcher alone. Accepted.
- `api_request_diff` as a read action for the approvals screen, and the three extra actions, are accepted.
- `stelle api hosts` and `stelle api cookies clear` are accepted. STL-13 adds a UI-only route for host lists.
- Async httpx on its own loop so cancel works: accepted. Folder variables between collection and environment: accepted. Cross-host means cross-origin, with the http-to-https upgrade allowed: accepted.
- Redaction and request files: a value that is only a `{{variable}}` template isn't a secret and shouldn't be hidden; literal tokens stay hidden and the editor offers to move them to the secret store. Gap found in review: an API key auth `value` written literally in a file isn't hidden from MCP callers, because its key name doesn't match. Both fixed in STL-12.
- Map `*_not_found` errors to 404 in the server's status table. STL-13.
- No DNS timing: accepted. README stays as it is until STL-14.

## STL-10, 3 Dec 2026

### Dependencies and checks

- Python, in the `api` extra: ruamel.yaml 0.19 (MIT) for the collection files, h2 4.4 (MIT) so a request can ask for HTTP/2, and Brotli 1.2 (MIT) so `br` responses decode. h2 brings hpack 4.2 and hyperframe 6.1 (both MIT). Licences checked on each project's PyPI page. httpx was already a core dependency.
- Context7 wasn't available in this session. APIs were checked against the installed packages and their type declarations, and by running them: ruamel.yaml's round-trip loader, composer and scalar types, httpx 0.29's async client, redirects, digest auth and cookie jar, and httpcore 1.0's trace events.
- `uv run poe check` passes in three and a half minutes here: 1,407 Python tests (4 skipped, 4 slow ones left out), 164 Vitest tests and the licence check over 392 packages. The 262 API tests take about 20 seconds.
- The server imports `stelle.api` when the extra is installed, the same way it imports `stelle.data`. Nothing else in the server changed, so the new error codes answer with HTTP 400 until someone adds them to the status table.

### YAML library and file format

- ruamel.yaml in round-trip mode. PyYAML drops comments and can't keep a file's layout.
- ruamel keeps comments, key order and quoting, but writes its own spacing and list indentation. A file written by hand with other spacing would change on lines nobody edited. So an edit is rendered twice, before and after, and only the lines that differ are put into the original text. If the result doesn't read back as the request, Stelle uses ruamel's whole rendering, and after that writes the file afresh.
- Saving a request that hasn't changed writes nothing.
- New files: block style, two-space indent, keys in a fixed order (id, name, method, url, query, headers, body, auth, variables, settings), defaults left out, text of several lines as a literal block, no anchors, no folded lines.
- Every scalar is read as its text. `010`, `yes` and `1e3` are strings unless the field is a number or boolean. Files are read with ruamel's composer, so no YAML tag builds an object.
- A changed value keeps the old value's quotes. A changed line is re-spaced by ruamel. A file with aliases is rewritten whole when edited.
- Query, headers, form fields and multipart parts are lists of rows with `name`, `value` and an optional `enabled`, so order and repeats survive.
- Request ids are `req_` and twelve hex digits, written on first save. A request is found by path or id. Two files with one id are `request_id_conflict`.
- Duplicate keys, unknown keys, nesting over 50 and files over 5 MB are `invalid_collection_file`. Messages give the file and line and never quote the content.
- Hypothesis runs 150 examples for the round trip and 100 for the one-header edit, with no deadline. The two take about 7 seconds.

### Variables

- Folder variables sit between the collection's and the environment's. The brief names three levels and doesn't place folders.
- A URL that starts with `/` goes after the collection's `base_url`, which is also a variable.
- `{{secret:name}}` works inside a value and `secret:name` as a whole value. Both resolve at send time only.
- Braces that don't hold a valid name are left alone, so JSON bodies need no escaping.

### Secret host binding

- The lists are in `.stelle/api/secret-hosts.json`, a private file, keyed by secret name. The secret backends differ too much to hold metadata themselves, and the env backend is read-only.
- `*.example.com` matches subdomains at any depth and not `example.com`. `*.com` is refused. IP addresses match exactly. International names are compared in ASCII form. Ports and schemes aren't part of an entry.
- A secret with no list goes nowhere. An unreadable file allows nothing. Deleting a secret leaves its list.
- Setting a list is `HostBindings.set`, which takes `ui` and `cli` and refuses other actors. Only `stelle api hosts set` calls it. There is no server route yet, since nothing would use it before STL-13.
- "A send that contains a secret always asks" had to hold without changing the dispatcher, which looks only at a call's arguments. Both send actions take `uses`, a list of `secret:<name>`. The engine refuses an MCP send that uses a secret missing from it with `secret_not_declared`. `api_read_request` returns the list to pass.
- A URL with a username or password in it is refused with `invalid_url`.

### Sending

- The send runs as a core job, on its own event loop with httpx's async client. The stage brief says sync inside a job. The sync client can't be interrupted while it waits on a socket, and cancel has to stop within a second, so this departs from it.
- Stelle follows redirects itself. "Cross-host" is read as cross-origin: a change of scheme, host or port, except `http` to `https` on default ports. The body is kept only on 307 and 308.
- A send to Stelle's own port is refused by name for local addresses, and after a name lookup for other hosts. Ports come from `.stelle/server.json` and `.stelle/cli.json`.
- Cookie jars are per collection and environment. A send without a collection keeps no cookies. `stelle api cookies clear` empties one.
- Proxy and certificate variables in the environment are honoured, as with curl.
- Header values are sent as Latin-1. Control characters and anything outside Latin-1 are `invalid_header`.
- A JSON body is sent as its text and never parsed, so invalid JSON can be sent on purpose.
- The `http2` setting offers HTTP/2. No test negotiates it, because the test server speaks HTTP/1.1.

### Timing findings

- httpcore's trace gives `connection.connect_tcp` and `connection.start_tls`, started and finished, on new connections only.
- It has no event for the name lookup. The lookup happens inside `connect_tcp`, so `connect_ms` includes it and there is no DNS field.
- A request on a reused connection has no connect or TLS time. The result reports those of the last connection the send opened.
- `ttfb_ms` is the final hop's time to response headers. `total_ms` starts when the first request goes out, so it covers every redirect.

### History and results

- History is SQLite at `.stelle/api/history/history.sqlite` with bodies in files beside it. Search by URL text, method, status and date needs an index, which a folder of JSON files wouldn't give.
- A body up to `max_body_mb` is kept whole. A bigger one goes to `.stelle/cache/api/` and the entry keeps the first megabyte. Both count towards `history_max_mb`.
- A send that fails after going out raises its error and is in the history. A send refused before going out isn't, and the audit log has it.
- Response headers and bodies are scrubbed of resolved secret values and their common encodings before they're stored. Other transformations aren't caught.
- httpx logs each request's address at INFO and httpcore logs headers at DEBUG. A filter drops their records while a send is running. The leak test found this.
- The core redactor hides values under keys such as `token` and `password`. `api_read_request` therefore returns `[redacted]` for a token written out in a file, and saving `[redacted]` back keeps the file's value.

### Actions and command line

- Three actions beyond the brief's table, all read: `api_send_status` and `api_cancel_send` for a send that outlasts the wait, and `api_request_diff` so an approval can show a save's diff without the approvals module changing.
- Commands beyond `stelle api send`: `stelle api hosts list`, `stelle api hosts set` and `stelle api cookies clear`. Without them a secret couldn't be given a host at all.
- `stelle api send` uses the running server when there is one and its own process otherwise. Both go through the dispatcher as `cli`.

## STL-09 review, 3 Dec 2026

- Install from the release wheel, as the README says. Committing the built UI or building it at install time with Node are both worse.
- An MCP network call that sends a secret always asks, even with network allowed. Accepted.
- `data_create_table` takes one read-only `SELECT` only. Accepted.
- The 2.4 MB demo video stays in the repository.
- Firefox E2E checks pages held but not heap. Accepted.

## STL-09, 2 Dec 2026

### Review items from STL-07 and STL-08

- Explain refuses SQL over 100,000 characters, 500 levels of nesting or 10,000 items with `explain_too_complex`, and stops after 10 seconds. About 1,000 chained `OR`s used to hit Python's recursion limit and come back as `internal_error`. Trees are walked without recursion, and lineage no longer copies the whole tree for each output column.
- `data_schema` returns each source's mode, and the Sources tree shows whether a file is linked or imported.
- Unsaved notebook edits are written to `.stelle/drafts/` on every edit. After a restart the UI offers the draft back. Saving, discarding or deleting the notebook removes it.
- With `log_ui_and_cli` on, notebook save, create, rename and delete, and setting or deleting a secret, write audit entries as `ui` or `cli`, named `notebook_save`, `notebook_create`, `notebook_rename`, `notebook_delete`, `secret_set` and `secret_delete`. They stay routes and commands, not MCP tools.
- A cell inserted before a bare LF line in a file with CR line endings no longer joins the two into one CRLF. Hypothesis found it.

### Windows and process handling

- On Windows, private files and `.stelle/` get a protected access list with one entry for the current user, set through the Windows API. `icacls /inheritance:r` left the login's default entries in place, which the release workflow's Windows job caught.
- File moves retry briefly, and deletes skip files Windows still has open. CSV exports open their own file so it's closed before the rename.
- `stelle stop` no longer waits on a server that has exited but wasn't reaped, which happened when the MCP bridge had started it. On Windows, cancelling a cell wakes one that's sleeping.
- Tests stop the servers they start with `stelle stop`. On Windows the venv's `python.exe` is a launcher, so the server is its child, and Popen can't send SIGINT there.

### Security

- Every finding and fix is in `docs/release/v0.1.0-security.md`, with what was accepted and why.
- A network call that sends a secret always asks, even with network allowed for the session. Attaching a database with a password therefore always needs an approval from MCP.
- `data_create_table` takes one read-only `SELECT`, checked by both parsers and run with file access off. It used to accept any SQL, which made the write allowance much wider than it looked.
- Spreadsheets are read in a child process with a memory cap on Linux and a 10-minute limit everywhere.
- Results stop at `[data] max_result_mb`, 8192 by default.
- Sign-in links reach the browser through a private file, `.stelle/ui/open.html`, not its command line, and the server answers them with a page rather than a redirect.

### Release

- The version is 0.1.0. `release.yml` runs on tags and on `workflow_dispatch`: it builds the UI and the wheel, installs and smoke-tests the wheel on Linux, Windows and macOS, runs the OS-dependent tests on Windows and macOS, and publishes the GitHub release on a tag. It never runs on ordinary pushes.
- The README installs the wheel from the GitHub release. The brief asked for `uv tool install git+https://github.com/glebium5000/Stelle`, but that installs without the web UI, since the built UI isn't in the repository. For Gleb: keep the wheel, commit the built UI, or build it in a hatch hook that needs Node at install time.
- E2E runs every spec in Chromium and Firefox. Heap is read through the DevTools protocol, so only Chromium checks it; Firefox checks the pages held.
- The demo is recorded by a Playwright script in `ui/apps/stelle/demo/`, outside the E2E suite, and re-encoded with ffmpeg to 2.4 MB so it can live in the repository.
- Context7 wasn't available in this session. APIs were checked against the installed packages, their type declarations and by running them: the Windows security API through ctypes, pyarrow's CSV writer, Playwright's projects and video, and the MCP SDK client.
- No new dependencies.

## STL-07 review, 2 Dec 2026

- Keep `data_propose_python_cell` as its own destructive-class action. A write allowance must never let a client plant Python that runs on the next Run all.
- Notebook plumbing stays as routes for now. In STL-09, save, create, rename and delete write audit entries when `log_ui_and_cli` is on, without becoming MCP tools.
- Cell SQL reaching the read-write connection inside `CREATE VIEW`, behind the sqlglot guard and with external access off, is accepted.
- Dependants rerun when the changed cell runs; typing only marks them stale. Accepted.
- SQL cells can't read Python cells. Accepted for stage 1.
- The ten new error codes are fine.
- Unsaved notebook edits should survive a server restart: STL-09 saves drafts under `.stelle/`.
- pandas by default with decimals as floats is fine. Polars stays optional and untested.

## STL-07, 2 Dec 2026

### Dependencies and checks

- Python, in the `data` extra: pandas 3.1 (BSD-3-Clause), for the frames Python cells get. It brings numpy 2.5 (BSD-3-Clause, with bundled parts under 0BSD, MIT, Zlib and CC0-1.0), python-dateutil 4.0 (BSD-3-Clause) and tzdata (Apache-2.0). Dev only: Hypothesis 6.170 (MPL-2.0), with sortedcontainers (Apache-2.0). Licences checked on each project's PyPI page.
- npm, in `ui/packages/ui`: vega 6.4, vega-lite 6.5, vega-embed 7.4 and vega-interpreter 2.3 (all BSD-3-Clause), micromark 4.0 and micromark-extension-gfm 3.0 (MIT), @codemirror/lang-python 6.2 and @codemirror/lang-json 6.0 (MIT). Licences checked on the npm registry and against the licence file in each package. They add 116 packages underneath, mostly d3 modules (ISC) and vega's own (BSD-3-Clause). The licence check passes with no exceptions.
- Polars isn't a dependency. Cells can ask for a Polars frame if it's installed. That path wasn't run here.
- Nothing renders charts on the server. PNG and SVG export comes from the chart drawn in the browser, so vl-convert wasn't needed.
- Context7 wasn't available in this session. APIs were checked against the installed packages and their type declarations, and by running them: DuckDB 2.0.1 (schemas, search path, view comments, `extract_statements`, attaching), sqlglot 30.36 scopes, vega-embed 7 options, micromark 4, CodeMirror 6.
- The built app is one 1.47 MB script (448 KB gzipped), up from 1.26 MB. Vega is a second file of 846 KB (291 KB gzipped), loaded the first time a chart is drawn.
- `uv run poe check` passes in two minutes here: 1,043 Python tests (2 skipped, 3 slow ones left out), 161 Vitest tests and the licence check over 387 packages. The new Python tests add about 35 seconds.

### File format

- Cells are fenced blocks whose language is `sql`, `python` or `vega-lite`, any case. Everything else is prose, including fenced blocks in other languages. Fences are found the CommonMark way at the top level only. A fence in a block quote, or in a list item indented four spaces or more, stays prose.
- The parser keeps each segment's exact text and joins them to write, so the round trip doesn't depend on understanding the Markdown. Bytes that aren't UTF-8 survive a save. In the UI they show as the replacement character, and editing that cell writes it.
- Cell ids are up to 63 letters, digits and underscores, compared without case. New cells get `cell_1`, `cell_2` and so on, charts included.
- Prose is whatever sits between two cells. Text added next to prose joins it, so there are never two prose cells in a row.
- A cell added through Stelle gets one blank line on each side. Adding one to a file with no final newline gives its last line one.
- If new code has a line that would close the fence, the fence gets longer. An unclosed fence at the end of a file is closed when its cell is edited.
- Hypothesis runs 300 examples for the round-trip properties and 200 for the edit ones, with no deadline. The file takes about 7 seconds.

### SQL cells

- Views live in the workspace database, one schema per notebook, as the brief says. DuckDB 2.0.1 can't attach an in-memory database to a read-only instance, and a writable file attached there would have given the read-only instance something to write to. Temporary views per connection would have worked without any write, but they aren't a schema and `data_query` couldn't see them.
- So defining a view is a write: it takes the write lock, waits for running queries, and reopens the read-only instance afterwards. One open and close took about 40 ms here. Views that are already right are left alone, so running an unchanged cell writes nothing.
- A cell's text reaches the read-write instance only as the body of `CREATE VIEW`. Three things keep that safe: the sqlglot guard, DuckDB's own parser having to see exactly one `SELECT` (it found the second statement in `select 1; drop table t`), and a connection with file access off. `Database.write` gained `external_access=False` for it. Gleb to confirm he is happy with cell text reaching the read-write instance at all.
- Because the views are real, `data_query` can read `nb_demo.monthly_revenue`. The schema browser doesn't list them.
- Schema names: `nb_` plus the notebook's name when it's lower-case letters, digits and underscores, otherwise a slug with eight hex digits of a hash.
- Dependants rerun when you run the changed cell, not as you type. Typing marks them stale at once. Running on every keystroke would start queries on half-written SQL. Gleb to confirm this reading of "when a SQL cell changes".
- A run covers the cell and the SQL cells downstream of it, not the cells it reads. Those only need their views. A cell that fails leaves its readers stale.
- A plain table name that is neither a cell nor in DuckDB's catalog is an error on the cell before it runs. Qualified names and file paths are left to DuckDB.
- Each cell holds one read-only statement. `CREATE TABLE` in a cell is refused, with a pointer to `data_create_table`.
- Cell runs aren't in the query history. They'd swamp it on every Run all.
- `results.py`, `guard.py`, `database.py` and `engine.py` changed so cells could share the Arrow writer, the guard's wording and the locked write. All are inside `src/stelle/data/`.

### Outputs and states

- An output's key is a hash of the cell's language, id and source and of the keys of what it reads. Reverting an edit finds the old output again. A run id on each output is how a rerun of unchanged SQL makes its readers stale.
- A stale cell keeps showing its last output, dimmed. Without that, typing in one cell blanked every result below it.
- 200 outputs are kept per notebook. That isn't a setting yet.

### Python cells

- One process per notebook, started as a script with `-P`, talking JSON lines over its stdin and stdout. It starts in about 50 ms. The first cell that imports pandas takes about half a second more.
- pandas by default, since `stelle.sql` has to return something and pandas is what most notebooks use. Decimals come back as floats, as DuckDB's `.df()` gives them, so a sum of a `DECIMAL` column isn't a column of Python objects.
- The kernel never opens the database. `stelle.sql` and `stelle.cell` go through the server's read-only path, and rows travel as Arrow files in the notebook's cache folder.
- SQL cells can't read Python cells. Making a DataFrame a table would mean writing it into the workspace database on every run. Charts and other Python cells can read them.
- Reads are found by reading the code for `stelle.cell("...")` and `stelle.sql("...")` with literal arguments, and topped up with what the cell asked for when it ran.
- Cancel is a real `SIGINT` on Linux and macOS and `_thread.interrupt_main()` on Windows. A cell that ignores it for three seconds has its kernel killed. Measured here: a `time.sleep(60)` cell stopped in well under a second.
- An interrupt names the run it is for. One that arrives before the cell's code has started stops it as it starts, and one that arrives after the cell finished can't stop the next cell.
- The kernel stops when you leave the notebook's screen, and when the server stops. There's no idle timeout: a notebook left open keeps its process.
- `STELLE_SECRET_*` and `STELLE_SECRETS_PASSPHRASE` are taken out of the kernel's environment. It is still not a sandbox. `docs/architecture/security.md` says what it can reach.

### MCP and approvals

- Six actions: `data_list_notebooks`, `data_read_notebook`, `data_propose_cell`, `data_run_notebook_cell`, and two the brief's table doesn't name, `data_propose_python_cell` and `data_run_python_cell`, both destructive.
- Running Python needed its own action because an action has one class and the dispatcher was off limits. `data_run_notebook_cell` refuses Python cells for MCP clients. The dispatcher decides whether a call waits before the action sees which cell it names, so a client that sends a Python cell to `data_run_notebook_cell` gets `pending` like any write, and the refusal comes when you approve. The approvals screen says so on that request.
- A waiting run shows the cell's code on the approvals screen, SQL as well as Python, read from the notebook as it is then.
- Proposing Python is its own destructive action too, which goes past the brief. With one write-class action, a client could change a Python cell without asking while the write allowance was on, and the code would run on your next Run all. Gleb to confirm, or to fold it back into `data_propose_cell`.
- Proposals write the file, not the open copy. If the notebook is open with unsaved edits, you're asked which to keep. An MCP client can't run cells while there are unsaved edits.
- A proposal can create a notebook and can add prose (`language: "markdown"`). It can't delete a cell.
- The approval's diff isn't stored with the approval, since `core/approvals.py` was off limits. The approvals screen asks a route for it, so a waiting proposal shows the diff against the file as it is now. Once approved, the diff that was applied is in the result. `stelle approvals` in the terminal shows the arguments, as before.
- The UI's own plumbing is routes, not actions: the open copy, save, resolve, cancel, close, create, rename, delete and output pages. As actions they would all have become MCP tools, and editing the open copy would have been a way round the Python rule. They take the UI and CLI tokens. Their results go through the redactor. Gleb to decide whether save, create, rename and delete should be actions, so they can be audited when `log_ui_and_cli` is on.
- `core/errors.py` gained ten codes: `notebook_not_found`, `notebook_exists`, `invalid_notebook_name`, `notebook_changed`, `notebook_unsaved`, `cell_not_found`, `cell_not_runnable`, `invalid_cell`, `python_error` and `kernel_failed`. The file wasn't on the brief's list or ruled out.

### UI

- The server holds the open copy, so parsing and editing the format exist once, in Python. The page sends typing after 400 ms and before any run or save. Unsaved edits are in the server's memory, so they're lost if the server stops.
- Notebooks is a second button in the rail, with its own list. The open notebook is in the address, `/notebooks/demo`.
- A cell's editor keeps what you typed until focus leaves it, even after the server has it, so the server's tidied copy can't move the cursor.
- Charts draw the first 5,000 rows of their cell and say so when there are more. The form's aggregation runs in the browser on those rows.
- The chart palette was checked with a colour-blindness and contrast script, light and dark separately. `docs/design.md` lists it.
- Markdown images show as their alt text, so opening a notebook fetches nothing.
- Shortcuts: Ctrl+Enter (⌘↵) runs the cell, Ctrl+Shift+Enter (⌘⇧↵) runs all, Ctrl+S (⌘S) saves, Ctrl+. (⌘.) cancels.
- The CodeMirror wrapper takes a language, can grow with its text and can follow its `value`. The Data view's editor is unchanged.

### Demo and tests

- `examples/demo` is a workspace with one notebook. Its data isn't committed: the README gives the one command that builds it. It uses the default keyring backend, so on a machine without a keychain, switch `stelle.toml` to `env` as the E2E server does.
- Playwright: 27 tests pass locally with 50,000 rows, 14 existing and 13 new, in about a minute. `e2e.yml` needed no new steps, since the job already runs every spec. Its comment now mentions notebooks. Screenshots are in `docs/screenshots/stl-07/`, taken by the spec when `STELLE_SCREENSHOT_DIR` is set.
- The MCP flow was tested three ways: through the dispatcher as `mcp:test`, with the MCP token over HTTP in Playwright, and by hand through `stelle mcp` with the MCP SDK's own client (list, read, propose and approve, run a SQL cell after approval, a Python run left waiting). That last run isn't a test in the suite.
- Not checked: Windows and macOS, Firefox and Safari, a run of the E2E workflow on GitHub, and Claude Code itself as the client.

## STL-08 review, 2 Dec 2026

- Bernoulli sampling with an approximate sample size is fine, and so is rebuilding cached profiles once.
- The changes to `data/models.py`, `data/engine.py` and `data/explain.py` outside the brief's list are accepted; the settings and the MCP cap needed them.
- `SchemaSource` should carry link or import mode so the tree can show it again. STL-09.
- Ctrl/Cmd+Shift+E and Ctrl/Cmd+Shift+F stay.
- Explain's two failure cases (about 1,000 chained `OR`s hit the recursion limit; 300 or more output columns runs for minutes) get input limits and a time limit in STL-09, since an MCP client can send either.

## STL-08, 2 Dec 2026

### Dependencies and checks

- New: `@fontsource-variable/ibm-plex-sans` 5.3 and `@fontsource/ibm-plex-mono` 5.3, both OFL-1.1, in `ui/packages/ui`. Licence checked on the npm registry's metadata, the LICENSE file in each package and IBM's own licence file in the Plex repository. No new Python dependencies.
- The licence check allows OFL-1.1 only for npm packages under `@fontsource/` and `@fontsource-variable/`. OFL anywhere else, including a Python package, still fails as unknown. Tests cover both.
- Context7 wasn't available in this session. APIs were checked against the installed type declarations (CodeMirror, Radix, lucide-react, sonner, TanStack Query) and by running them. lucide-react 1.85 names the warning triangle `TriangleExclamationPoint`.
- `uv run poe check` passes: 851 Python tests (2 skipped, 3 slow ones left out), 101 Vitest tests and the licence check, in about a minute and a half. Playwright, run separately: 14 tests pass locally with 50,000 rows (8 existing, 6 new). The E2E workflow wasn't run on GitHub from this session.

### Typeface

- IBM Plex Sans (variable) for the interface and IBM Plex Mono for SQL, JSON and hashes. Plex Sans digits are all 600 units wide by default, so columns of numbers line up without a feature switch. It's legible at 13px and has distinct `1`, `l` and `I`. The reasoning is in `docs/design.md`.
- Only the weights the UI uses are bundled: the sans variable file (normal and italic) and mono 400, 400 italic and 500. That's 27 font files, 544 KB, each script loaded only when a page needs it.

### Sampling

- The brief asked to try `USING SAMPLE` in every profile query instead of a temp table. It lost. Kept instead: a seeded Bernoulli sample copied once into a temp table, replacing the reservoir sample. Sample size is now about `sample_rows`, not exact. Gleb to confirm.
- Timings on 4 cores and 15 GB, DuckDB's default memory limit, a Parquet view over the transactions fixture, `sample_rows` 1,000,000, mean of two runs:

  | Method | 5M rows | 20M rows |
  | --- | --- | --- |
  | Every row, no sampling | 4.3 s | 22.4 s |
  | Temp table, reservoir (before) | 9.1 s | 16.5 s |
  | Temp table, Bernoulli (kept) | 2.9 s | 4.7 s |
  | `USING SAMPLE` in every query, reservoir | 66 s | 110 s |
  | `USING SAMPLE` in every query, Bernoulli | 6.7 s | 16.0 s |
  | `USING SAMPLE` in every query, system | 4.8 s | 10.1 s |

- Accuracy at 20M, kept method against every row: 1,000,592 rows profiled; top values of `amount` 100, 500 and 1,000 in both; mean 159.33 against 159.80; quartiles within 1%; the busiest `ts` bin is the burst week in both; null rates within 0.0005. At 5M the top values and the busiest bin match too.
- Per-query reservoir rescans the whole table for every query. Per-query Bernoulli repeats the scan more often than one copy costs. System sampling is fast but keeps whole blocks of 2,048 rows, and on the clustered fixture it moved the busiest `ts` bin from the burst week to another one.
- Seeded Bernoulli gave the same rows over 16 repeated queries, with 1 and 4 threads, on Parquet and on a native table.
- `PROFILE_VERSION` is 2, so every cached profile is rebuilt once.
- `tests/data/test_sampling_slow.py` (marked `slow`) runs the comparison at 20M rows and took 103 s.
- Under the 1,000,000-row exact distinct threshold, profiling 5M rows whole (4.3 s) beat the old reservoir sample (9.1 s). With the default `sample_above` of 10M that case doesn't come up.

### Back end

- `[data] sample_above` and `sample_rows` are settings. `ProfileIn`'s two fields are now optional and fall back to them, and so does the profile an import starts. `models.py` and `engine.py` weren't in the brief's list; both changes were needed for the import's profile to use the settings.
- Explain for MCP callers over 20,000 characters: positions go first (`start` and `end` null, column `references` empty), then column reads, then the last item of the longest list, repeatedly. `ExplainOut.note` says what was left out. This made `start` and `end` optional in `models.py`, and `explain.py` got two `or 0` fallbacks for pyright.
- All sixteen data action docstrings were rewritten to say when to use the action, what it returns and whether it needs approval.
- New route `GET /api/audit/entries` (UI and CLI tokens): newest first, with `offset`, `limit` up to 500, the total, and every tool and actor in the log for the filters. `GET /api/audit` stays as it was for scripts.
- Found, not fixed: `explain_sql` hits Python's recursion limit on about 1,000 chained `OR`s and comes back as `internal_error`, and a statement with 300 or more output columns didn't finish in several minutes (150 took under a second). Worth an issue.

### UI

- The schema tree and autocomplete use one `data_schema` call. The tree no longer says whether a file is linked or imported, since `data_schema` doesn't return the mode. Gleb to decide whether `SchemaSource` should carry it.
- The profile panel calls `data_profile_table` with `wait_seconds` 0.5 and checks a running profile every second. Refresh passes `refresh: true` once, then checks without it, so it doesn't restart its own job. After an import the panel opens on the first new source and shows its background profile when it finishes.
- Profile from a result lists the workspace tables its SQL reads, found with `data_explain_sql` when the menu opens. CTEs and table functions aren't listed.
- Explain works on the statement under the cursor, or the selection, like Run. Explain's offsets count code points and the editor counts UTF-16 units, so the UI converts them; the tests use SQL with an emoji. When the SQL changes after an explain, the panel says so and stops highlighting rather than guessing where things moved.
- Format formats the selection, or the whole editor. The change is one undo step. If the editor changed while the request was out, nothing is replaced.
- Shortcuts: Ctrl+Shift+E (⌘⇧E) explains, Ctrl+Shift+F (⌘⇧F) formats, Alt+P opens the profile panel. In Firefox, Ctrl+Shift+E also opens the network monitor when DevTools has focus.
- Approvals poll every two seconds and the rail count comes from the same list. A request that arrives while the app is open gets a toast with a Review button; ones already waiting when it opens only show in the count.
- The audit filter's dates are whole days in the browser's time zone, sent as UTC instants.
- Failed E2E runs upload Playwright's output for seven days (`actions/upload-artifact@v7`), only on failure.

## STL-05 review, 2 Dec 2026

- Keep the fixture change. Bursts in one March week and round amounts of 100, 500 and 1,000 make the planted patterns visible in a profile.
- Sampling limits become `[data]` settings in `stelle.toml` in STL-08, still overridable per call.
- Sampling above 10 million rows: try `USING SAMPLE` per query instead of building a temp table, and measure above 5 million rows. STL-08.
- `data_explain_sql` stays uncapped for now. If MCP output size becomes a problem, cap by dropping spans first.
- Reusing `source_not_found` and `query_failed` is fine.
- sqlglot is capped below 31 because explain's span recording uses its private parser internals. Raise the cap only after the explain corpus passes on the new version.

## STL-05, 2 Dec 2026

- No new dependencies. Context7 wasn't available in this session. sqlglot 30.36 and DuckDB 2.0.1 APIs were checked against the installed packages and by running them.
- The transactions fixture changed. All bursts now fall in the week of 2 to 9 March, and round amounts are 100, 500 or 1,000 instead of any whole hundred up to 2,000. Before, neither showed up per column: bursts were spread over the year, too thin for a 20-bin histogram, and each of the 20 round amounts was rarer than amounts near 1.00. Now the burst week's bin has about 3,400 rows against about 2,450 for the others, and the round amounts are the top three values. `scripts/fixtures/` wasn't in the brief's list. Gleb to confirm, or to change the acceptance test instead.
- Plural credential names: the word `tokens` counts as a credential when the word before it is `access`, `api`, `app`, `auth`, `bearer`, `client`, `csrf`, `id`, `jwt`, `oauth`, `personal`, `refresh`, `session` or `xsrf`. Otherwise it's a count of model tokens. `docs/architecture/core.md` says so too.
- Profile sampling limits are arguments of `data_profile_table` (`sample_above`, 10,000,000, and `sample_rows`, 1,000,000), not settings. A `[data]` setting needs `core/settings.py`, which the brief ruled out. Gleb to decide whether to add one.
- No new error codes, since `core/errors.py` was off limits. An unknown table is `source_not_found`; a profile that DuckDB can't run is `query_failed`.
- Distinct counts are exact up to 1,000,000 profiled rows and DuckDB's HyperLogLog estimate from `SUMMARIZE` above that. Quartiles come from `SUMMARIZE`, so they're approximate. Outlier fences use those quartiles.
- Flag thresholds: mostly null is over 90%; numbers or dates as text is 90% or more of non-blank values; id-like text needs at least 20 values, 95% or more distinct, no whitespace and at most 64 characters. Only text columns can look like ids.
- A profile waits up to 30 seconds by default, longer than a query's 10, so most profiles come back in one call. A second call while a profile of the same table runs gets the same job. Profiles share the job runner's four workers with queries.
- Profile cache: one JSON file per table in `.stelle/cache/profiles/`, matched on the fingerprint, a profile version and the sampling settings. A linked file's fingerprint is size and modification time; anything else's is row count and a hash of the schema, as the brief says. An imported table changed outside Stelle with the same row count and schema keeps its old profile until `refresh`.
- After an import, each new source's background profile job id is `profile_job_id` in `data_import_file`'s result. The field is new and optional.
- Explain positions come from a subclass of sqlglot's DuckDB parser that records what each `_parse_*` method consumed. It relies on the parser's private `_index` and `_tokens`, so a sqlglot upgrade could shift spans; the corpus snapshots and the span test would catch it.
- Spans are half-open character offsets, like Python slices: `sql[start:end]` is the item's text.
- Explain covers the first statement and warns about the rest. Statements other than queries get a type, a sentence and the target; `INSERT`, `CREATE ... AS`, `UPDATE` and `DELETE` also get their query or filters. `PIVOT`, `COPY`, `ATTACH`, `SET` and similar get a generic sentence.
- Explain qualifies with partial qualification allowed and validation off, then checks names itself, so unknown names are warnings. If qualifying fails, it tries again without expanding stars, then explains the unqualified tree with a warning.
- Output columns get their input columns from sqlglot's lineage by position, not name, so two outputs called `name` don't mix up their sources.
- `data_explain_sql` isn't capped for MCP callers. The brief didn't ask for it, and a capped breakdown would lose positions. A very long statement can return more than 20,000 characters. Gleb to decide.
- `data_format_sql` writes `IS NOT NULL`, `NOT IN` and `NOT BETWEEN` where sqlglot would put `NOT` in front. sqlglot still rewrites `x::INT` as `CAST(x AS INT)`, FROM-first queries as SELECT-first, and `--` comments as `/* */`, and may move a comment to the next clause. A comment that would be lost, or a result that parses to a different statement, leaves the SQL unchanged.
- `data_schema` and `data_profile_table` stay under 20,000 characters for MCP callers by leaving out columns (and, for profiles, histograms first), with a note saying how to get them.

## STL-06 review, 2 Dec 2026

- Fonts: allow the SIL Open Font Licence (OFL-1.1) for font packages only, so a typeface with good tabular figures can be bundled and the UI looks the same on Windows, macOS and Linux. Chosen in STL-08.
- The extra routes are accepted: `PUT /api/secrets/{name}` keeps passwords out of action calls, and editor tabs live in `.stelle/ui/`.
- Workspace file listing stays in `server/` until another tool needs it, then moves to the core.
- Hand-written API types are fine while action outputs are untyped in the OpenAPI schema.
- `docs/architecture/security.md` gets the one-time sign-in links and the secrets route in STL-08.

## STL-06, 2 Dec 2026

### Design direction

- The direction is in `docs/design.md`. The grid is banded like green-bar printout paper, three rows plain and three tinted, so the eye can follow a wide row. The rest is flat panels, 1px lines, cool grey-green neutrals and a ballpoint-blue accent.
- System fonts, with tabular figures for numbers. The web fonts worth using are under the SIL Open Font Licence, which isn't on the licence list. Gleb to decide whether to allow OFL fonts and pick one.
- Body text is 13px and grid rows 24px. Numeric columns are right-aligned, nulls show as a faint italic `null` and negative numbers are red.

### Components and dependencies

- In `ui/packages/ui`: radix-ui 1.8 (MIT), cmdk 1.1 (MIT), @tanstack/react-table 9.3 (MIT), @tanstack/react-virtual 3.14 (MIT), react-resizable-panels 4.27 (MIT), the CodeMirror 6 packages (MIT) with @lezer/highlight (MIT), class-variance-authority 0.7 (Apache-2.0), clsx 2.1 (MIT), tailwind-merge 3.7 (MIT), lucide-react 1.85 (ISC) and sonner 2.0 (MIT). In the app: @tanstack/react-query 5.108 (MIT), zustand 5.1 (MIT) and apache-arrow 21.2 (Apache-2.0). Dev only: @playwright/test 1.65 (Apache-2.0). Licences checked on the npm registry's metadata for each package and by `pnpm licenses list`. The licence check passes.
- Context7 wasn't available in this session. APIs were checked against the installed type declarations, the docs TanStack Table ships in its package, and by running them. TanStack Table 9, react-resizable-panels 4 and lucide-react 1 all changed their APIs from the versions most examples use.
- The components follow shadcn/ui's structure (Radix underneath, `cva` variants, a `cn` helper) and were written for these tokens rather than copied in with the shadcn CLI. The toast is sonner, as in current shadcn.
- Icons are re-exported from `@stelle/ui`, so the app imports UI pieces from that package only.
- The data grid uses TanStack Table for columns only: sizes, resizing, visibility and sort state. Rows never go through the table. TanStack Virtual draws the visible rows straight from the page cache. Past 8 million pixels of rows (about 333,000 rows) the scroll area is capped and the scroll position is stretched over the real rows, because browsers cap an element's height near 33 million pixels in Chrome and 18 million in Firefox.
- The SQL editor uses PostgreSQL's CodeMirror dialect with DuckDB's extra keywords. CodeMirror's SQL completion only offers columns after `table.`, so a second completion source offers the columns of every table the current statement names after `FROM` or `JOIN`.

### Data view

- Pages are 2,000 rows of Arrow IPC. The cache keeps at most three and drops the least recently used. It cancels requests for pages that scrolled out of view.
- A query starts with `data_query` (`limit: 0`, `wait_seconds: 0.3`), then polls `data_job_status` every 200 ms. Column types come from one `data_get_page` row, since Arrow types aren't DuckDB's type names.
- Sorting wraps the query as `SELECT * FROM (<query>) AS q ORDER BY 3 DESC`, by column position, so duplicate column names still sort. Filters use quoted names and quoted values. Each sorted or filtered run is a new query, so it shows in history as its own entry. `DESCRIBE`, `SHOW`, `SUMMARIZE` and `EXPLAIN` results can't be sorted or filtered.
- Editor tabs are saved in `.stelle/ui/editor-tabs.json` through `GET` and `PUT /api/workspace/editor-tabs` (UI token only). Browser storage is kept per port, and the port can change between launches.
- The database dialog saves a typed password with `PUT /api/secrets/{name}` (UI token only), which answers with the reference only, then calls `data_attach_database` with `secret:<name>`. `GET /api/secrets` lists names for the "saved secret" choice. A workspace on the `env` backend can't save secrets this way, since that store is read-only.
- The approvals screen lists pending approvals without buttons. Approving still happens with `stelle approvals`. STL-08 adds the buttons.
- The UI's API types are written by hand in `ui/apps/stelle/src/api/types.ts`, not generated with `@hey-api/openapi-ts` as spec section 8 says. Action outputs are a plain object in the OpenAPI schema, so a generated client would type them as `unknown`. Gleb to decide whether to give each action route its own response model and generate the client later.

### Server and CLI

- New routes: `GET /api/data/results/{id}/pages` (UI and CLI tokens), `GET /api/workspace/files` (UI), `POST /api/session/ui-link` (CLI) and `POST /api/server/stop` (CLI). The secrets and editor-tab routes above are also new. The brief didn't list them. Gleb to confirm.
- The pages route sends `X-Stelle-Total-Rows` with the page.
- The workspace file listing is in `server/workspace_files.py`, because the brief kept this task out of `core/`. It skips `.stelle/`, hidden folders and symlinked folders, and stops at 2,000 files. Gleb to decide whether it moves to the core.
- `stelle open` gets a one-time code that works for five minutes and is kept in the server's memory. Opening it sets the same UI cookie as the launch link. With `--no-browser`, or when no browser opens, it prints the link.
- `stelle stop` asks the server to stop through the API with the CLI token, the same graceful shutdown as Ctrl+C, and waits up to 15 seconds. Without `cli.json` it sends SIGTERM to the PID in `server.json`. On Windows that fallback isn't available and it says so.
- The security page doesn't mention the one-time links or the secrets route yet, since this task's brief didn't cover that file. Worth a line in STL-08 or STL-09.

### Packaging

- `pnpm -C ui build` writes to `src/stelle/server/static`. uv_build includes that folder in both the wheel and the sdist although it's gitignored. Checked by building both. A wheel built before the UI is built serves the "UI isn't built" page. `release.yml` doesn't build the UI yet; that's STL-09.
- The built app is one 1.26 MB script (380 KB gzipped). It loads from 127.0.0.1, so it isn't split.

### Tests

- Vitest: 20 tests in `ui/packages/ui` and 40 in the app, run by `uv run poe check`.
- Playwright: 8 tests in `ui/apps/stelle/e2e`, run with `pnpm -C ui e2e` and by the `ui` job in `e2e.yml`, which takes a `rows` input for the fixture size. They passed here with 50,000 and with 5,000,000 rows. With 5 million rows the grid reached the last row, never held more than three pages, sorted the whole result correctly and the JS heap was 37 MB. That's the heap reported by Chrome's DevTools protocol; total process memory wasn't measured.
- The database dialog test intercepts the secrets and attach calls in the browser and checks the action call carries `secret:<name>` and never the password. A real Postgres attach from the dialog wasn't run.
- Not checked: Windows and macOS, Firefox and Safari, and a run of the E2E workflow on GitHub.

## Planning, 2 Dec 2026 (after STL-04)

- STL-05 and STL-06 run in parallel. STL-06 builds the Data view on the STL-04 actions only; the profile and explain panels move to STL-08.
- The E2E workflow runs the Postgres and MySQL attach tests on GitHub's runners, manual trigger only. Both passed on the first run.
- frontend-design is vendored in `.claude/skills/frontend-design` next to humanizer.

## STL-04 review, 2 Dec 2026

- Guard 1 refusing `DETACH`, `USE` and other session statements is enough. The engine doesn't need to reopen after one.
- Action descriptions stay as docstrings. STL-03's registry already reads them.
- Adding error codes to `errors.py` and a `[data]` section to `settings.py` is fine.
- Integration fixes at merge: the server now imports `stelle.data` so the data tools reach MCP clients, and STL-04's action tests read the dispatcher's redacted JSON output.
- Not yet run: SQLite, Postgres and MySQL attach. DuckDB's extensions and Docker weren't available in the build session or the review. Gleb to run `uv run pytest -m db` locally.

## STL-04, 2 Dec 2026

- Dependencies in the `data` extra: duckdb 2.0.1 (MIT), sqlglot 30.36 (MIT), pyarrow 26.0 (Apache-2.0), python-calamine 0.10 (MIT), PyYAML 6.0 (MIT) and XlsxWriter 3.3 (BSD-2-Clause). Dev only: pyarrow-stubs (BSD-2-Clause) and types-PyYAML (Apache-2.0), because pyright runs strict and pyarrow and PyYAML ship no types. Licences checked on each project's PyPI page. The licence check passes.
- Context7 wasn't available in this session. DuckDB 2.0, sqlglot 30 and python-calamine APIs were checked against the installed packages and by running them.
- Read-only mechanism: one process, never two instances at once. DuckDB 2.0.1 refuses a second connection to the same file with different settings in one process, and a process holding the file read-write locks other processes out, so a separate read-only worker can't open it while the server writes. Queries run in a read-only instance with `enable_external_access = false`, `allowed_paths` limited to linked files, and `lock_configuration = true`. Writes wait for queries, close that instance, open the file read-write and close it again. A write that can't get in within 30 seconds fails with `database_busy`.
- Guard 2 lets through `DETACH` of an attached database, `USE`, `SET search_path`, `SET VARIABLE`, `write_log`, temp tables and temp macros. They change no data and write no file, but `DETACH` hides an attachment from other queries until the instance reopens. Guard 1 refuses all of them, and the tests check that. Gleb to decide whether that's enough or whether the engine should reopen the instance after a query that changes its attachments.
- Guard 1 also refuses functions that change state or run SQL from a string (`query`, `query_table`, `json_execute_serialized_sql`, `checkpoint`, `enable_*`, `disable_*`, `duckdb_secrets` and others). Reading a file that isn't a source is a read, so guard 1 allows it; guard 2 refuses it.
- sqlglot parses `EXPLAIN` and most `SHOW` forms as a generic command. Guard 1 checks the statement after `EXPLAIN` itself, and accepts `SHOW` only with a plain name, `TABLES`, `ALL TABLES` or `DATABASES`. `PIVOT` as a statement and `PRAGMA` are refused even when they only read.
- Result cache format: Arrow IPC files, zstd-compressed, batches of up to 65,536 rows, with a JSON sidecar holding the columns, total rows and batch offsets. Pages are read through a memory map, one batch at a time. Parquet was the other option; IPC reads a batch without a Parquet decoder and maps straight to what the HTTP API sends.
- Result limits: 50 results and 24 hours by default, set with `[data] max_results` and `max_result_age_hours`.
- History storage: SQLite at `.stelle/data/history.sqlite`, from the standard library. It's searchable and indexed, and safe with several writers. JSON Lines would have needed a full scan to search, and DuckDB would have needed its own file lock.
- Extension handling: `INSTALL` runs only inside `data_attach_database`, which is a network action. Reopening a workspace only loads extensions, and autoinstall and autoload are off in the read-only instance. Once downloaded, extensions live in `~/.duckdb/extensions` and attaching works offline.
- Excel writer: XlsxWriter, in constant-memory mode. DuckDB writes `.xlsx` only through its `excel` extension, which downloads at runtime. Exports to Excel stop at 1,048,575 rows with `export_too_large`.
- Passwords for Postgres and MySQL go into a temporary DuckDB secret, so they never appear in an `ATTACH` string, and error messages are scrubbed of them. Plain-text passwords are refused with `plain_text_secret`, in actions and in `sources.yaml`.
- MCP clients can't attach a database writable. The UI and CLI can, and it only affects the read-write instance; queries always see attachments read-only.
- CSV encodings other than UTF-8 are copied to UTF-8 in `.stelle/cache/sources/` instead of using DuckDB's `encodings` extension, which downloads at runtime. Detection is BOM, then strict UTF-8, then cp1252, then Latin-1.
- Bad CSV rows fail the import unless `skip_bad_rows` is set. Line numbers are the file's physical lines, worked out from DuckDB's byte offsets, so a quoted newline counts as a line.
- Linking Excel keeps a Parquet copy of the sheet in the cache and rebuilds it when the file's size or modification time changes. DuckDB can't read `.xlsx` without the `excel` extension.
- `data_create_table` refuses an existing name. Replacing a table means removing it first with `data_remove_source`, which is destructive.
- `data_cancel_job` is `read`, as the brief says: it stops work and changes no data.
- Action descriptions are the functions' docstrings. The registry has no description field, so STL-03 needs to read `spec.func.__doc__` for MCP tool descriptions. Gleb to confirm, or add a `description` field to the registry.
- Core files touched beyond the brief's list: `errors.py` gains the data error codes, and `settings.py` gains a `[data]` section (`allowed_folders`, `max_results`, `max_result_age_hours`). Both changes only add lines. Neither is one of the three files STL-03 changes.
- New error codes: `job_not_found`, `query_not_read_only`, `query_failed`, `query_cancelled`, `result_not_found`, `database_busy`, `source_not_found`, `source_exists`, `invalid_source_name`, `invalid_sources_file`, `path_not_allowed`, `file_not_found`, `file_exists`, `unsupported_file`, `file_has_bad_rows`, `plain_text_secret`, `attach_failed` and `export_too_large`.
- Tests: `slow` is excluded by default (`addopts = -m "not slow"`); `db` tests run by default and skip without the databases. Fixtures are built in a session-scoped temp folder, never committed.
- Fixture generators build data in DuckDB from hashes of the row number and seed, on one thread. Same seed, same bytes, checked by the tests. The planted patterns are labelled in a `planted_pattern` column so stage 2 can check what it finds.
- Not run in this session: the SQLite, Postgres and MySQL attach tests. The session's network couldn't reach `extensions.duckdb.org` from DuckDB, and there's no Docker daemon. Those tests skip here and need a run on a machine with both.

## STL-03 review, 2 Dec 2026

- A third credential, the CLI token in `.stelle/cli.json` (0600), is accepted. It acts as `cli` so `stelle approvals` reaches the running server.
- Secret keys are matched word by word. `access_tokens`, `refresh_tokens` and similar plural credential names should still match by key; tightened in a later task.
- Add `stelle stop` for the background server the bridge starts, and `stelle open` to reach the UI of a running server. Both in STL-06.
- Keep httpx alongside mcp's httpx2 for now.
- Accepted as built: the UI token lasts the whole launch; the bridge uses the MCP SDK's low-level `Server`.

## STL-03, 2 Dec 2026

- Dependencies: fastapi 0.165 (MIT), uvicorn 0.55 (BSD-3-Clause), mcp 2.3 (MIT) and httpx 0.29 (BSD-3-Clause). Licences checked on each project's PyPI page. They pull in starlette, httpx2, httpcore, httpcore2, idna, click and sse-starlette (BSD-3-Clause); anyio, h11, mcp-types, jsonschema, jsonschema-specifications, referencing, rpds-py, PyJWT, attrs, truststore and annotated-doc (MIT); python-multipart and opentelemetry-api (Apache-2.0); certifi (MPL-2.0); and on Windows only, pywin32 (PSF). The licence check passes.
- mcp 2.x brings httpx2, a fork of httpx, and starlette's test client uses it. The CLI and the bridge use httpx as the brief asks. Dropping httpx for httpx2 would save a dependency. Gleb to decide.
- Context7 wasn't available in this session. The MCP SDK API was checked against its README in the installed package metadata and its source, and FastAPI, uvicorn and httpx against the installed packages.
- The bridge uses the SDK's low-level `mcp.server.Server` with `on_list_tools` and `on_call_tool`, not `MCPServer`. Tools come from the registry at run time as JSON schemas, and `MCPServer` builds them from decorated Python functions.
- A third token. `stelle approvals` has to reach the running server as the user, so that held arguments and session allowances apply, and the MCP token can't approve. The server writes a CLI token to `.stelle/cli.json` (mode 0600) next to `server.json`, and calls with it act as `cli`. Gleb to confirm.
- The UI token works for the whole launch, not once, so the printed link can be opened again. The cookie holds the UI token. Its name includes the port (`stelle_ui_7240`), because cookies aren't separated by port.
- Tokens travel as `Authorization: Bearer <token>`. The cookie and the `?token=` URL only accept the UI token.
- `Host` must be `127.0.0.1:<port>` or `localhost:<port>`, in any case. A missing `Host` is refused. A request without `Origin` is allowed, since the CLI and the bridge don't send one.
- Added `GET /api/tools`, which lists the registry's actions with their description, input schema and whether they need approval. The bridge builds its tools from it, so it doesn't import the registry.
- The MCP token can read one approval (`GET /api/approvals/{id}`) but not the list.
- Server error codes beyond the core's: `not_authenticated` (401), `forbidden_host`, `forbidden_origin` and `not_permitted` (403), `invalid_request` (422), `not_found`, `method_not_allowed`. Core codes added: `server_already_running`, `server_not_started` and `no_free_port`.
- `internal_error` responses carry a fixed message. The server logs the scrubbed message without a traceback. The uvicorn access log is off, because the first request's URL holds the UI token.
- `Completed.output` is now the output as redacted JSON, not the output model.
- An action that raises something other than `StelleError` now reaches the caller as `StelleError("internal_error")` with the message scrubbed using the call's arguments. The original exception is its `__cause__`. Before, it was raised unchanged and could carry a password passed by value.
- Secret keys are now matched word by word, after splitting on separators and camelCase. A key with the word `count`, `limit`, `max` or `min` (or `counts`, `limits`, `maximum`, `minimum`) isn't a secret. Matching whole words keeps `admin_password` a secret. The word `tokens` on its own is ignored, so `access_tokens` and `oauth_tokens` no longer match, which follows the brief. `passphrase` now matches. Gleb to confirm.
- `ActionContext` has `started_at`, when the dispatcher started, for `stelle_ping`'s uptime. `@action` takes a `description`, defaulting to the function's docstring, and `ActionRegistry.describe()` returns each action as `ActionInfo`.
- The built-in actions live in `core/builtin.py`. `approval_status` is an action like the others, so it becomes a tool the same way. `stelle_note` takes one line of 1 to 1,000 characters.
- MCP tool annotations: `read_only_hint` for read actions, `destructive_hint` for destructive ones and `open_world_hint` for network ones.
- The MCP client name comes from the client's MCP handshake. Characters an actor can't have become `-`, it's cut to 64 characters, and an empty name becomes `unknown`.
- Ports: 7240 or the next free one, trying 50. `--port` works the same way from the given port. The socket is bound before uvicorn starts and handed to it, so nothing can take the port in between.
- `stelle serve` refuses to start when `server.json` names a running process (`server_already_running`). A file whose process is gone is replaced. Checking a PID on Windows uses `OpenProcess`, because `os.kill` there ends the process. Not tested on Windows.
- uvicorn raises SIGINT or SIGTERM again after its graceful shutdown, and the default SIGTERM handler ended the process before `server.json` was removed. `stelle serve` installs handlers that turn the signal into an exception it catches.
- The bridge starts `python -m stelle serve --no-browser` in a new session, with its output in `.stelle/server.log`. The server keeps running after the bridge stops. There's no `stelle stop` yet. Gleb to decide.
- A server started that way prints no link, since the link holds the token, so there's no way into the web UI for it yet. Gleb to decide for STL-06, for example a `stelle open` command.
- When a request fails to connect, or gets 401 because the server restarted with new tokens, the bridge reads `server.json` again, starting a server if needed, and retries once.
- `stelle approvals` uses the server when `cli.json` names a running process, and the files otherwise. `list` shows pending approvals unless `--status` says otherwise. `approve` exits 1 when you decline or the action fails. With `--json`, the preview and prompt go to stderr and stdout holds only the result.
- `--workspace` (`-w`) defaults to the current folder, or `STELLE_WORKSPACE`. Typer's rich tracebacks are off, because they print local variables.
- The passphrase prompt only appears when stdin is a terminal. `stelle secrets set` reads stdin when it isn't one and drops one trailing newline.
- `pnpm -C ui build` writes to `src/stelle/server/static`, which is gitignored. Getting it into the wheel is left for the release task.
- `tests/test_cli.py` moved to `tests/cli/test_root.py`. The leaky test actions moved to `tests/core/helpers.py` so the server and CLI leak tests share them.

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
