# API engine

`src/stelle/api` keeps API requests as YAML files, fills in their variables, sends them with httpx, and records what came back. Every capability is a core action registered with the dispatcher, so HTTP routes, CLI commands and MCP tools call it through `Dispatcher.call`.

Importing `stelle.api` registers the actions. The server does that when the `api` extra is installed. Each workspace gets one `ApiEngine`, created on the first API action and reused after that.

There is no UI for it yet. You use it through `stelle api send`, the actions over HTTP, and MCP.

## Modules

| Module | What it holds |
| --- | --- |
| `actions.py` | The eleven `api_*` actions and their docstrings, which MCP clients see as tool descriptions |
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

### Hidden values

The core's redactor hides any value under a key such as `token` or `password` that isn't a `secret:` reference. So `api_read_request` shows a bearer token written out in a file as `[redacted]`, and the save diff does too. A caller that reads a request, changes something else and saves it sends `[redacted]` back. Saving keeps the value the file has there. With nothing to keep, the save is refused with `invalid_arguments`.

A token that is only `{{secret:name}}` is returned as `secret:name`, which the redactor leaves alone. A token that is a plain variable, such as `{{token}}`, is hidden like any other value under that key.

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
4. Resolve the secrets, build the request and its masked twin, check each secret against its allowed hosts, and refuse Stelle's own server.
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
| `none` | Nothing, even when a level above sets auth |

A request's auth is its own, or the nearest folder's, or the collection's. A header row named `Authorization` wins over auth.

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

A send whose address leads to the port Stelle's server listens on is refused with `own_server_refused`. Otherwise an agent could call the server's API, which takes its approvals. The ports come from `.stelle/server.json` and `.stelle/cli.json`. A local name such as `localhost` or `127.0.0.1` is refused outright. Any other host on that port is looked up first and refused if it resolves to this machine.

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
- Binary bodies aren't included.

The UI and CLI get up to 2,000,000 characters, the headers as they are, and binary bodies base64-encoded up to 2 MB.

## Command line

```
stelle api send <collection>/<path> [--env name] [--json]
stelle api hosts list [--json]
stelle api hosts set <secret> [host ...]
stelle api cookies clear <collection> [--env name]
```

`stelle api send` goes through the running server when there is one, so it shares that server's history and cookies. Otherwise it runs in the command's own process. Either way it goes through the dispatcher as `cli`. It prints the request line, the status line, the response headers and the body. `--json` prints the whole result.

`stelle api hosts set` replaces the hosts a secret may be sent to. With no hosts, the secret may go nowhere.

## Settings

```toml
[api]
allowed_folders = []
max_body_mb = 10
history_max_entries = 1000
history_max_mb = 500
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

## Tests

`tests/api/server.py` is a FastAPI server the tests send to, started once per run on a free port: echo, redirects and a loop, each auth type, cookies, gzip and Brotli, chunked and slow responses, large bodies, an image, binary and invalid JSON. A second copy runs over TLS with a certificate nothing trusts.

`tests/api/test_secret_leaks.py` sends secrets in every place a request can hold one, to a server that echoes them back, then searches every result, error, approval, audit entry, history entry, stored body, file under the workspace and log record for the values.
