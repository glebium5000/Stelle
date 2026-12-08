# API engine

`src/stelle/api` keeps API requests as YAML files, fills in their variables, sends them with httpx, and records what came back. Every capability is a core action registered with the dispatcher, so HTTP routes, CLI commands and MCP tools call it through `Dispatcher.call`.

Importing `stelle.api` registers the actions. The server does that when the `api` extra is installed. Each workspace gets one `ApiEngine`, created on the first API action and reused after that.

There is no UI for it yet. You use it through `stelle api send`, the actions over HTTP, and MCP.

## Modules

| Module | What it holds |
| --- | --- |
| `actions.py` | The reading, sending and saving actions and their docstrings, which MCP clients see as tool descriptions |
| `schema.py` | Pydantic inputs and outputs for the actions, and the limits on what MCP clients get back |
| `models.py` | The file models: requests, folders, collections, environments, auth and bodies |
| `yamlio.py` | Reading and writing the YAML files, and editing one in place |
| `store.py` | `CollectionStore`: listing, finding a request by path or id, loading and saving |
| `variables.py` | `{{name}}` resolution, dynamic values and secret references |
| `request.py` | Turning a request into what goes on the wire, and its masked twin for the history |
| `hosts.py` | Which hosts each secret may be sent to |
| `engine.py` | `ApiEngine`: checks, the send job, redirects, timing, large bodies and cancel |
| `cookies.py` | One cookie jar per collection and environment |
| `history.py` | Send history in SQLite, with response bodies beside it |
| `results.py` | The models a send produces: the request as sent, the response, timing and the history entry |
| `literals.py` | Finds credentials written out in a request file, by where they sit, and hides them |
| `move.py` | Moves a written-out credential into the secret store |
| `tree.py` | Creating collections and folders, renaming, moving, reordering, duplicating and deleting, and saving environments |
| `tree_actions.py` | The actions for `tree.py`, and listing and clearing cookie jars |
| `oauth.py` | OAuth 2.0: getting, storing and refreshing tokens, and browser sign-in with PKCE |
| `sigv4.py` | AWS Signature Version 4 |
| `quiet.py` | Silences httpx, httpcore and Authlib logging while a request or token call is in flight |

Routes that aren't actions are in `src/stelle/server/api_routes.py`: browser sign-in, token status, moving a credential, the hosts each secret may go to, and `/oauth/callback`. None of them is open to MCP clients.
| `transfer.py` | The import and export actions |
| `importers/` | Reading Postman, Bruno, Insomnia, OpenAPI and curl, taking credentials out, and laying the result out as files |
| `exporters/` | Writing a request as curl or code |

## Actions

| Action | Class | Does |
| --- | --- | --- |
| `api_list_collections` | read | Collections with their folders, requests and environments |
| `api_read_request` | read | One request as its file has it, and the secrets a send would use |
| `api_list_environments` | read | A collection's environments and their variables |
| `api_history` | read | Searches past sends by URL, method, status and date |
| `api_get_response` | read | A stored send: request, response, timing and a page of the body |
| `api_send_status` | read | Where a running send stands |
| `api_cancel_send` | read | Stops a running send |
| `api_request_diff` | read | What `api_save_request` would change, as a diff. Writes nothing |
| `api_send_saved` | network | Sends a saved request |
| `api_send` | network | Sends a request that isn't saved |
| `api_save_request` | write | Creates or changes one request file |
| `api_import_preview` | read | What `api_import` would bring in, without writing anything |
| `api_import` | write | Imports a file or a curl command into a new or existing collection |
| `api_export_code` | read | A saved request as curl or code |
| `api_create_collection`, `api_create_folder` | write | A new collection or folder |
| `api_rename_item` | write | A new name for a request or folder, and its file when that name is free |
| `api_move_item` | write | Moves a request or folder within its collection, or reorders it |
| `api_duplicate_request` | write | Copies a request next to itself with a new id |
| `api_delete_item` | destructive | Deletes a request, or a folder and everything in it |
| `api_save_environment` | write | Creates or changes an environment |
| `api_delete_environment` | destructive | Deletes an environment |
| `api_list_cookies` | read | A cookie jar's names, domains, paths and expiry, never values |
| `api_clear_cookies` | write | Empties a cookie jar |

`api_send_status` and `api_cancel_send` follow a send that outlasts `wait_seconds`, the way `data_job_status` and `data_cancel_job` follow a query. `api_request_diff` is how an approval shows its diff: a summary can't read the workspace, so the approvals screen calls this with the waiting call's arguments. Once a save is approved, the diff that was applied is in the result.

## Collection files

A collection is a folder under `collections/` with a `collection.yaml`:

```
collections/
  shop/
    collection.yaml
    environments/
      local.yaml
      prod.yaml
    list-orders.yaml
    admin/
      folder.yaml
      delete-user.yaml
```

Every other `.yaml` file is one request. Folders go as deep as twelve levels. `folder.yaml` sets a folder's name, auth, variables, settings and order. `environments/` at the top holds one file per environment. Files and folders that start with a dot, and links, are skipped.

A request file:

```yaml
id: req_3f9a1c0b7e2d
name: Create order
method: POST
url: /orders
query:
  - name: dry_run
    value: 'true'
    enabled: false
headers:
  - name: Accept
    value: application/json
body:
  type: json
  content: |
    {
      "sku": "{{sku}}"
    }
auth:
  type: bearer
  token: secret:shop_key
variables:
  sku: A-100
settings:
  timeout_seconds: 10
```

Keys come in that order. A key left at its default isn't written, so the smallest request is one `url:` line.

- `method` is any HTTP token and defaults to `GET`. It is sent in capitals.
- `url` is a full address, or a path that starts with `/`, which goes after the collection's `base_url`.
- `query`, `headers`, form fields and multipart parts are lists of rows, so order and repeats are kept. A row with `enabled: false` stays in the file and isn't sent.
- `body.type` is `none`, `json`, `form`, `multipart`, `text`, `binary` or `graphql`.
- `auth.type` is `inherit`, `none`, `bearer`, `basic`, `api_key` or `digest`. A request without `auth` inherits.
- `settings` holds `timeout_seconds`, `follow_redirects`, `max_redirects`, `verify_tls` and `http2`. Each is optional and inherited.

`collection.yaml` holds `name`, `base_url`, `auth`, `variables`, `settings` and `order`. An environment file holds `name` and `variables`. `order` lists file and folder names in the order to show them. Anything not listed follows, by name.

### Reading

Every scalar is read as the text in the file. `value: 010` is the string `010` and `value: yes` is `yes`, so what you see is what gets sent. The models turn that text into a boolean or number only where the field is one.

A file is refused with `invalid_collection_file` when it isn't a mapping, repeats a key, has a key the model doesn't know, nests more than 50 levels or is over 5 MB. The message names the file, the line or field and the problem. It never quotes the file. A broken file shows as an error on its own row in `api_list_collections` and doesn't hide the rest.

### Ids and paths

A request is named by its path, `shop/admin/delete-user`, or by its id. The id is `req_` and twelve hex digits. Stelle writes one the first time it saves a file, and it stays when the file is renamed or moved, so history and saved references keep working. A file written by hand has no id until then.

Two files with one id make `request_id_conflict`. Refer to the one you mean by path, and remove the copy's `id` line.

A path can't leave its collection, name `collection.yaml`, `folder.yaml` or anything under `environments/`, start a part with a dot, go through a link, or use a name Windows reserves. Those are `invalid_request_path`.

### Writing

New files are written in one fixed style: block style, two-space indent, keys in the model's order, text of several lines as a literal block, no anchors or aliases, lines never folded. Text that only round-trips with escapes, such as a line ending in a space, is double-quoted.

Saving a request that hasn't changed writes nothing. The file keeps its bytes and its modified time.

A change is applied to the file's own tree, key by key, with ruamel.yaml in round-trip mode. That keeps comments, key order and quoting. ruamel still writes its own spacing, so a list you indented by four would come back indented by two. To stop that, Stelle writes the tree back twice, before and after the change, and takes only the lines that differ between the two. Every other line is copied from the file as it was. So:

- Changing one header's value changes one line.
- Adding or removing a row touches only that row's lines.
- A new key goes where a new file would have it.
- A changed value keeps the quotes the old one had. A block that becomes one line is written as one line.
- A changed line is written with ruamel's spacing. Its comment stays.
- CRLF files stay CRLF.

The result is read back and compared with the request before it's saved. If it doesn't match, which can happen with aliases or unusual indentation, Stelle falls back to ruamel's whole rendering, and then to writing the file afresh in the fixed style. The file is replaced in one step, through a temporary file beside it.

`api_save_request` writes one request file and nothing else. It takes the whole request, so read first and send back everything you want to keep.

### Changing a collection

The order of a folder's contents is its `order` list, in `folder.yaml`, or in `collection.yaml` for the top level. The tree shows folders first, then requests, each in that order, then anything unlisted by name. A folder with no order shows by name, and stays that way until something in it is reordered or moved there with a position.

Renaming sets the display name and renames the file or folder to a lower-case, hyphenated form of it when that name is free. A request keeps its id, so references by id still work. Moving is within one collection: in another one, a request would inherit different auth and variables. Duplicating puts the copy right after the original, named `<name>-copy`, then `-copy-2` and on.

These edits change files the way saving a request does: comments and lines that didn't change stay as they were. Deleting a folder removes everything in it. Send history isn't touched by any of them.

### Hidden values

A credential written out in full in a request file, rather than as `{{secret:name}}`, is a literal. `literals.py` finds them by where they sit, not by their key's name:

- the secret fields of each auth type: a bearer token, a basic or digest password, an API key's `value`, an OAuth client secret, and the AWS keys and session token;
- header rows named `Authorization`, `Cookie`, `Proxy-Authorization`, or a name the redactor treats as secret, such as `X-Api-Key`;
- query rows, form fields, multipart text parts and request variables with such a name, and query parameters with such a name written into the URL.

A value is a literal when it has text other than an auth scheme word such as `Bearer`, and no `{{...}}` in it. `{{token}}`, `{{secret:name}}` and `Bearer {{token}}` aren't. A value built from variables is judged where those variables are defined.

`api_read_request` returns references as written and lists each literal in `written_out`, as a field path such as `auth.token`, `headers[0]` or `url.api_key` with a label. MCP clients get each literal as `[redacted]`. The UI and CLI get the file as it is, apart from what the core's redactor hides by key.

A caller that reads a request, changes something else and saves it sends `[redacted]` back. Saving keeps the value the file has there: under the same key, in the row with the same name (the one at the same position first), or in the URL parameter with the same name. With nothing to keep, the save is refused with `invalid_arguments`. The diff `api_request_diff` and `api_save_request` return to an MCP client hides every literal in the file, before and after, including lines the save doesn't touch.

`move_to_secret_store` in `move.py` takes one of those fields, saves its value as a new secret, sets the hosts the secret may go to, and writes `{{secret:name}}` in its place, keeping a scheme word before it. The save goes through the collection store, so only that line changes. It's for the UI and CLI only, and refuses a name already in the store and a read-only store. `stelle api secrets move` and `POST /api/requests/move-secret` call it.

## Variables

`{{name}}` is filled in wherever a request holds text: the URL, query, headers, body, auth, file paths and content types. Names start with a letter or underscore and can hold letters, digits, `_`, `.` and `-`. Spaces inside the braces are fine. Braces that don't fit that shape are left as they are, so a JSON body needs no escaping.

Values come from four levels, and a later level wins:

1. the collection's `variables`, plus `base_url`
2. each folder's `variables`, outermost first
3. the environment
4. the request's own `variables`

A value can use other variables. A loop is refused with `variable_cycle`.

Dynamic values are made fresh each time they appear:

| Name | Value |
| --- | --- |
| `{{$uuid}}` | A random UUID |
| `{{$timestamp}}` | Seconds since 1970 |
| `{{$isoTimestamp}}` | The time in UTC, such as `2026-12-03T14:05:09.120Z` |
| `{{$randomInt}}` | A whole number from 0 to 1000 |

A variable that isn't defined stops the send with `variable_not_found` before anything goes out. The message names the variable, the field it's in and the levels Stelle looked in.

### Secrets

`{{secret:name}}` inside a value, or `secret:name` as a whole value, refers to a secret. Resolving variables only records the name. The engine reads the value through the core's `Secrets.resolve()` when it sends, puts it in the outgoing request and nowhere else. It is never written back to a file. Everything kept afterwards is built from the masked form, where each secret is `secret:<name>`.

## Sending

A send goes through these steps, and the first four finish before anything touches the network:

1. Load the request with its collection, folders and environment, and work out its auth and settings.
2. Fill in the variables. This gives the plan: every field with its secrets still as names.
3. From an MCP client, check that every secret the plan uses is named in the call's `uses`. See [Secret host binding](security.md#secret-host-binding).
4. Resolve the secrets, get or refresh an OAuth token if the auth needs one, build the request and its masked twin, check each secret against its allowed hosts, and refuse Stelle's own server.
5. Run the exchange as a job, so it can be waited for and cancelled.

`api_send_saved` and `api_send` wait up to `wait_seconds`, 30 by default. A send that takes longer comes back as `running` with its `send_id`. A send that fails raises its error, and is in the history either way.

### Bodies

| Type | Sent as |
| --- | --- |
| `json` | The text, as `application/json`. It isn't parsed, so a body can be invalid JSON on purpose |
| `form` | `application/x-www-form-urlencoded` |
| `multipart` | `multipart/form-data`, each part text or a file |
| `text` | The text, with the content type you give |
| `binary` | A file's bytes, streamed |
| `graphql` | `{"query", "variables", "operationName"}` as JSON. The variables must be valid JSON |

A `Content-Type` header row wins over the body's own type.

Files for multipart and binary bodies are read only from inside the workspace or a folder listed in `[api] allowed_folders`. A path is resolved with links followed and checked again. Anything else is `path_not_allowed`, and `.stelle/` is never readable.

### Auth

| Type | Sends |
| --- | --- |
| `bearer` | `Authorization: Bearer <token>` |
| `basic` | `Authorization: Basic <base64 of user:password>` |
| `api_key` | The key as a header, or as a query parameter with `add_to: query` |
| `digest` | Answers the server's challenge, sending the request again with the answer |
| `oauth2` | `Authorization: Bearer <token>`, with a token Stelle gets and keeps. See below |
| `aws_sigv4` | `Authorization: AWS4-HMAC-SHA256 ...`, `X-Amz-Date` and, when set, `X-Amz-Security-Token` |
| `none` | Nothing, even when a level above sets auth |

A request's auth is its own, or the nearest folder's, or the collection's. A header row named `Authorization` wins over auth.

Written out in full, a credential is sent as written and hidden everywhere else: in the request kept in the history, and in the response if the server echoes it back.

### OAuth 2.0

```yaml
auth:
  type: oauth2
  grant: client_credentials        # or authorization_code
  token_url: https://id.example.com/oauth/token
  authorization_url: https://id.example.com/authorize   # authorization_code only
  client_id: stelle
  client_secret: "{{secret:id_client}}"
  scopes: [read, write]
  audience: https://api.example.com
  client_auth: basic               # or body
```

Authlib builds the token requests and the sign-in address. Stelle sends them with its own httpx client, so the same checks apply as to any send: the client secret goes only to the hosts on its list, and a token URL on Stelle's own server is refused. Redirects from the token URL aren't followed.

A token is a secret named `oauth-<collection>-<12 hex digits>`. The digits are a hash of the collection, grant, token and authorisation URLs, client id, scopes and audience, with variables filled in. Two requests with the same settings share a token. Changing the client secret keeps it. A different token URL never shares it. The refresh token, when there is one, is the same name with `-refresh`. `.stelle/api/oauth-tokens.json` keeps each token's collection, grant, token host, scope and expiry, never the token.

Before a send, Stelle uses the stored token unless it expires within 60 seconds. Then it refreshes it with the refresh token, or for client credentials gets a new one. For the authorisation code grant with no usable token, the send fails with `oauth_login_required`. If the API answers 401 to a stored token, Stelle gets a new one and sends once more. A 401 to a token it has just got isn't retried.

A token gets a host list when it's saved: the token URL's host, and the API's host when the UI or CLI caused the fetch. A token fetched for an MCP client's send goes only to the token host until the user adds more with `stelle api hosts set`. The refresh token goes only to the token host.

`uses` for a request with OAuth 2.0 auth holds the token's name and the client secret. `api_read_request` lists both. Every send that uses a token is a send with a secret, so an MCP client is asked each time.

Browser sign-in, the authorisation code grant with PKCE, is for the UI and CLI only:

1. `POST /api/oauth/logins` with the request returns a `login_id` and the address to open. The address holds a random `state` and an S256 code challenge. The verifier stays in the server's memory.
2. The provider sends the browser back to `http://127.0.0.1:<port>/oauth/callback`. The route takes no Stelle token. It hands `state`, `code` and any error to `OAuthLogins.complete`, which accepts each `state` once, within ten minutes, and exchanges the code.
3. `GET /api/oauth/logins/<login_id>` says whether it's `waiting`, `done`, `failed` or `expired`.

Some providers need the redirect address registered exactly, port included. `[api] oauth_redirect_port` fixes it: `stelle serve` and the MCP bridge then start the server on that port, and fail if it's taken. Starting a sign-in on a server running on any other port, from `--port`, is refused with `oauth_redirect_port_mismatch`.

`stelle api auth login` does all three, opening the browser and waiting. It needs the server running. `stelle api auth status` and `GET /api/oauth/token-status` show "token set, expires at ...", never the token.

For the client credentials grant, `POST /api/oauth/tokens` with the request gets a new token now instead of on the next send, and returns the same status. It calls `ApiEngine.fetch_token`, which refuses MCP clients and sign-in grants. The UI's "Get token" button uses it.

### SigV4

```yaml
auth:
  type: aws_sigv4
  access_key: "{{secret:aws_key}}"
  secret_key: "{{secret:aws_secret}}"
  session_token: "{{secret:aws_session}}"   # optional
  region: eu-west-2
  service: execute-api
```

`sigv4.py` signs each request just before it goes out, after variables are filled in and after the redirect handling has set the headers. So a redirect to the same origin is signed again for its new address, and one to another origin isn't signed at all. The signed headers are all but `Authorization`, `User-Agent`, `Expect`, `Connection` and `X-Amzn-Trace-Id`. The payload hash is of the body as sent. S3 gets `X-Amz-Content-SHA256` and its path as sent; other services get the path normalised and encoded again, as AWS does.

The history keeps `Authorization` with the access key as `secret:<name>` and `Signature=[redacted]`, and the session token header as its reference. A signature works for a while, so it's also scrubbed from responses.

### Settings

| Setting | Default | |
| --- | --- | --- |
| `timeout_seconds` | 30 | For connecting and for each wait on the server. Past it, `request_timed_out` |
| `follow_redirects` | true | Off, the redirect itself is the response |
| `max_redirects` | 10 | Past it, `too_many_redirects` |
| `verify_tls` | true | Off, the certificate isn't checked and the result carries a warning |
| `http2` | false | Offers HTTP/2. The server can still answer in HTTP/1.1 |

Settings are inherited from the collection, then each folder, then the request.

Proxy and certificate variables in the environment, such as `HTTPS_PROXY` and `SSL_CERT_FILE`, are honoured, as curl does.

### Redirects

Stelle follows redirects itself, one hop at a time, so it can check each one. Each hop is listed in the result with its status, address and time.

- 301, 302 and 303 turn the request into a `GET` without a body. 307 and 308 keep the method and body.
- A redirect to another origin drops `Authorization`, `Proxy-Authorization`, `Cookie`, every header that held a secret, and digest auth. Going from `http` to `https` on the same host and default ports counts as the same origin.
- Whatever still holds a secret, such as the body on a 307, is checked against that secret's hosts for the new address. If it isn't allowed, the send stops with `secret_host_not_allowed` and the second host gets nothing.
- Each hop is checked against Stelle's own server.

### Cookies

Each collection has one jar per environment, and one for sends without an environment, under `.stelle/api/cookies/<collection>/`. Cookies a response sets are saved there and sent with later requests to the hosts they belong to. A send without a collection starts with no cookies and keeps none.

The files are readable by you only. `stelle api cookies clear <collection> [--env name]` empties a jar.

### Stelle's own server

A send whose address leads to the port Stelle's server listens on is refused with `own_server_refused`. Otherwise an agent could call the server's API, which takes its approvals. The ports come from `.stelle/server.json` and `.stelle/cli.json`. A local name such as `localhost` or `127.0.0.1` is refused outright. Any other host on that port is looked up first and refused if it resolves to this machine. The same goes for redirects, for an OAuth token URL, and for addresses written as `[::1]`, `[::ffff:127.0.0.1]`, `127.1` or a single number such as `2130706433`.

### Timing

| Field | Measures |
| --- | --- |
| `total_ms` | From the first request going out to the last byte of the body |
| `ttfb_ms` | The final request, until its response headers arrive |
| `download_ms` | Reading the body |
| `connect_ms` | Opening the TCP connection, name lookup included |
| `tls_ms` | The TLS handshake |

`connect_ms` and `tls_ms` come from httpcore's trace events. httpcore has no event for the name lookup on its own, so there is no DNS time. A hop that reuses the connection has no connect, so the two fields are those of the last connection opened.

### Large bodies

A response body up to `[api] max_body_mb`, 10 by default, is kept whole with its history entry. A bigger one streams to `.stelle/cache/api/<send id>.body`. The entry keeps the first megabyte and the path, and the result's note says so.

Compressed responses are decoded: gzip, deflate and Brotli.

### Cancelling

`api_cancel_send` stops a send at once, whether it's connecting, waiting or downloading. The send is recorded as `cancelled`, without a response, and a half-written cache file is removed.

## Import and export

`stelle.api.importers` reads a Postman v2.1 collection or environment, a Bruno folder, an Insomnia v4 or v5 export, an OpenAPI 3.0 or 3.1 file, or one curl command, and turns it into collection files. `stelle.api.exporters` writes a saved request as curl for bash or PowerShell, or as httpx, requests, fetch or Go code. Neither uses a third-party converter. `docs/decisions.md` has how each format maps, under STL-11.

### Importing

An import goes through four steps:

1. Read the source. From MCP, only a file inside the workspace or a folder in `[api] allowed_folders`, never `.stelle/`. Files over 20 MB are refused.
2. Turn it into a draft with the format's importer: folders, requests, environments, collection variables and auth, and a list of what was left out.
3. Replace every credential with a `{{secret:<name>}}` reference (`importers/credentials.py`).
4. Lay the draft out as files (`importers/writer.py`), skipping any request whose file is already there.

`api_import_preview` stops after step 4 and returns the report. `api_import` writes the files. Everything goes into one collection: a new one named after the source, or an existing one with `into`, which keeps its own base URL, auth and variables.

The report lists the requests, folders and environments that came in, each thing left out with where it was and why, and `credentials`: each secret the imported files refer to, where the source had it, and the hosts its requests go to. Put each value in the secret store and set its hosts before sending.

An MCP client calls `api_import_preview` first and passes its `requests` as `creates`. The approval lists them. If the import would create anything else by the time it's approved, it stops with `import_changed`.

A curl command can hold a token, and an MCP call's arguments are kept in the approval and the audit log. So the input model replaces the command with a copy that has its credentials as references before anything keeps it.

### Exporting

An export starts from the same plan a send uses, with the chosen environment's variables filled in, so the code sends the same method, address, headers, auth and body in the same order.

Secrets are never filled in. curl keeps `{{secret:name}}`. Code reads each secret from its `STELLE_SECRET_<NAME>` environment variable, the one the env secret store reads, with a comment saying which. `uses` in the result lists them. For an MCP client, a credential written out in the request file comes out as `[redacted]`.

Body files are paths relative to the workspace, so run the code from there. What a library can't do, such as digest auth in fetch, is a comment in the code and a line in `notes`.

### Tests

`tests/api/fixtures/import/` has a hand-written export for each format with folders, variables, several body types, auth and credentials, and broken ones: bad JSON, an old version of each format, a `$ref` loop and a Bruno folder without `bruno.json`. `test_export_against_server.py` sends a set of requests with Stelle, then runs the curl export in bash and the httpx and requests exports in Python against the test server and checks the server got the same thing. It parses the fetch export with Node and the Go export with gofmt. Each is skipped if its tool isn't installed.

## History

Every send that reaches the network is recorded under `.stelle/api/history/`: one row in `history.sqlite`, and the response body in `bodies/`. An entry holds:

- the request as sent: method, address, headers and body, with each secret as `secret:<name>`;
- the response: status, headers, size, content type and where the body is;
- timing, redirects, warnings and the secrets used;
- who sent it, when, and whether it finished, failed or was cancelled.

A request body over 100,000 characters is cut. File bodies are recorded as the file's name and size.

`api_history` searches by text in the URL, method, HTTP status and date, newest first. The oldest sends are dropped past `[api] history_max_entries`, 1000 by default, or when stored bodies pass `[api] history_max_mb`, 500 by default.

A send refused before it goes out, for a missing variable or a host that isn't allowed, isn't in the history. The audit log has it.

Response bodies and headers are searched for the values of the secrets Stelle has resolved, as they are and percent-encoded, JSON-escaped or as the basic auth token. Each is replaced by its reference before anything is stored, so a server that echoes your key back doesn't put it in the history. A server that sends it back transformed some other way isn't caught.

Cookie values are kept as they are, in the history and the jars. They come from the server and aren't Stelle secrets, so nothing replaces them.

## What MCP clients get back

- A body comes 20,000 characters at a time. `api_get_response` reads on with `offset`.
- In a JSON body, every array is cut to its first 200 items. `raw: true` returns the text as it is.
- The note beside the body says what was left out and how to get it.
- The values of `Authorization`, `Cookie`, `Set-Cookie` and `Proxy-Authorization` are `[redacted]`, in the request and the response.
- A credential written out in a request file is `[redacted]` in `api_read_request` and in save diffs. See [Hidden values](#hidden-values).
- Binary bodies aren't included.

The UI and CLI get up to 2,000,000 characters, the headers as they are, and binary bodies base64-encoded up to 2 MB.

## Command line

```
stelle api send <collection>/<path> [--env name] [--json]
stelle api hosts list [--json]
stelle api hosts set <secret> [host ...]
stelle api cookies clear <collection> [--env name]
stelle api auth login <collection>/<path> [--env name] [--no-browser]
stelle api auth status [<collection>/<path>] [--env name] [--json]
stelle api secrets move <collection>/<path> <field> <name> --host <host> [--host <host> ...]
stelle api import <file> [--into collection] [--format auto|postman|bruno|insomnia|openapi|curl] [--name name] [--env-file file ...] [--json]
stelle api import --curl '<command>' [--into collection] [--json]
stelle api export <collection>/<path> [--as curl|curl-ps|httpx|requests|fetch|go] [--env name] [--json]
```

`stelle api send` goes through the running server when there is one, so it shares that server's history and cookies. Otherwise it runs in the command's own process. Either way it goes through the dispatcher as `cli`. It prints the request line, the status line, the response headers and the body. `--json` prints the whole result.

`stelle api hosts set` replaces the hosts a secret may be sent to. With no hosts, the secret may go nowhere.

`stelle api auth status` with no request lists every token Stelle keeps. `stelle api secrets move` takes a field as `api_read_request` lists it in `written_out`.

## Settings

```toml
[api]
allowed_folders = []
max_body_mb = 10
history_max_entries = 1000
history_max_mb = 500
oauth_redirect_port = 7240   # optional; unset means any port
```

## Errors

| Code | When |
| --- | --- |
| `collection_not_found`, `request_not_found`, `environment_not_found` | The name doesn't exist. The message lists what does |
| `request_id_conflict` | Two files have the same id |
| `invalid_collection_file` | A file can't be read as what it should be |
| `invalid_request_path` | A path that isn't a request inside a collection |
| `variable_not_found`, `variable_cycle` | A variable is missing, or refers back to itself |
| `secret_host_not_allowed` | A secret would go to a host that isn't on its list |
| `secret_not_declared` | An MCP call left a secret the request sends out of `uses` |
| `invalid_host_pattern` | An entry for a secret's hosts that isn't a host |
| `own_server_refused` | The address leads to Stelle's own server |
| `invalid_url`, `invalid_header`, `invalid_body` | The request can't be sent as written |
| `request_failed`, `request_timed_out`, `too_many_redirects` | The send went out and didn't finish |
| `send_not_found` | No send with that id is in the history |
| `invalid_auth` | Auth that can't be used as written, such as SigV4 with no region, or sign-in for a grant that has none |
| `oauth_token_failed` | The token URL refused the request or answered with something that isn't a token |
| `oauth_login_required` | The request needs a browser sign-in first |
| `oauth_login_failed` | The provider sent the browser back with an error |
| `oauth_state_invalid` | A sign-in callback with a `state` Stelle didn't hand out, already used, or older than ten minutes |
| `login_not_found` | No sign-in with that id |
| `secret_exists` | Moving a credential to a secret name that's taken |
| `literal_not_found` | Moving a field that holds no written-out credential |
| `import_failed` | The source can't be read or isn't what it should be. The message names the file and the place |
| `import_changed` | An approved import would now create other requests than the ones approved |
| `folder_not_found` | No folder at that path |
| `item_exists` | A create, rename, move or duplicate would take a name that's in use |
| `invalid_name` | An empty name |
| `invalid_move` | A move to another collection, or of a folder into itself |
| `oauth_redirect_port_mismatch` | A sign-in on a server that isn't on the fixed redirect port |

Codes ending in `_not_found` answer with HTTP 404 over the server's API. The rest answer 400 unless the server's status table says otherwise.

## Tests

`tests/api/server.py` is a FastAPI server the tests send to, started once per run on a free port: echo, redirects and a loop, each auth type, cookies, gzip and Brotli, chunked and slow responses, large bodies, an image, binary and invalid JSON. A second copy runs over TLS with a certificate nothing trusts.

`tests/api/oauth_server.py` is a fake OAuth 2.0 provider: client credentials, sign-in with PKCE and automatic consent, refresh, tokens that expire on demand, a wrong `state` or a refusal on the way back, and a resource that answers 401. Tests drive sign-in with httpx following redirects, through Stelle's server running for real.

`tests/api/fixtures/sigv4/` holds AWS's SigV4 test suite, 34 cases, copied from botocore's source distribution with its Apache-2.0 licence. `SOURCE.md` there says where it came from. Signed sends are also checked by signing again what the test server received.

`tests/api/test_secret_leaks.py` sends secrets in every place a request can hold one, to a server that echoes them back, then searches every result, error, approval, audit entry, history entry, stored body, file under the workspace and log record for the values.
