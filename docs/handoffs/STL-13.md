# STL-13 — API view in the UI

Issue: #29

> **The API section of the web app: collections tree, request editor, environments, response viewer, history, import dialog and copy as code. Plus the actions the UI needs that the engine doesn't have yet, and three items carried over from the STL-10 and STL-12 reviews.**

**Model:** Opus 5.5

## 1. Goal

You can do your everyday API work in Stelle's browser UI instead of Postman: browse and edit collections, build and send requests, switch environments, read responses, look back at history, import what you have and copy a request as curl or code. Everything you do in the UI uses the same actions Claude uses through MCP.

## 2. Context

Read first: `CLAUDE.md`, `docs/brief-api-stage1.md` (the UI section and the STL-13 row), `docs/design.md`, `docs/architecture/api-engine.md`, `docs/architecture/security.md`, and the STL-10 to STL-12 entries in `docs/decisions.md`.

The engine, import and export, OAuth, SigV4 and the MCP tools are done (STL-10 to STL-12). The UI talks to them through `/api/actions/<name>` and the OAuth routes in `src/stelle/server/api_routes.py`. Follow the data view's patterns: TanStack Query for server state, Zustand for UI state, CodeMirror 6 for editors, react-resizable-panels for layout, and only `ui/packages/ui` for primitives. The UI works from 1024px wide (STL-17).

## 3. Scope

**Touch:** `ui/apps/stelle/src/views/api/` (new), the app shell's navigation and command palette, `ui/packages/ui` only for primitives the view needs and the data view could reuse, `src/stelle/api/` and `src/stelle/server/` for the actions and routes below, tests, docs.

### Layout

- **API** in the left navigation, between Data and the PDF placeholder.
- Collections tree on the left, request editor in tabs in the centre, response pane below the editor by default with a toggle to put it beside (remembered per browser), history in a panel that opens from the left.
- Environment picker in the top bar of the view.
- Ctrl/Cmd+Enter sends. Every main action is in the command palette with its shortcut.

### Collections tree

- Collections, folders and requests, each request with its method in a small coloured label.
- Right-click and a `...` menu: new request, new folder, new collection, duplicate, rename, delete with a confirmation naming what goes.
- Drag to reorder inside a folder and to move between folders. Reordering changes only `folder.yaml`.
- Search by name, URL and method.

### Request editor

- Method picker (standard methods plus custom) and URL bar. `{{variables}}` are highlighted, and hovering one shows where its value comes from and the value, except for secrets.
- Tabs: Params (a table that stays in sync with the URL), Headers (enable and disable per row), Body (none, JSON, form URL-encoded, multipart with workspace files, raw with a content type, binary from a file, GraphQL query and variables), Auth (inherit, none, bearer, basic, API key, digest, OAuth 2.0 client credentials and PKCE, AWS SigV4), Variables, Settings (timeout, redirects, TLS verification with a warning when off, HTTP/2).
- JSON and GraphQL bodies use CodeMirror with highlighting and formatting.
- Unsaved changes show on the tab. Save with Ctrl/Cmd+S. Closing a tab with unsaved changes asks.
- **Literal secrets.** Values `api_read_request` lists in `written_out` show masked, with an offer to move each to the secret store. The move is the same core function `stelle api secrets move` uses. (STL-12 review)
- A send that uses a secret runs straight away from the UI, since the user is the one asking. Refusals such as `secret_host_not_allowed` and `secret_not_declared` show their message beside the send button.

### Auth

- OAuth 2.0 PKCE: a "Sign in" button starts the login through the existing routes, opens the provider in a new tab, and shows "token set, expires at ..." when it's done. Never the token.
- **Fixed redirect port.** An optional setting for providers that need an exact registered redirect address. Loopback with any port stays the default. (STL-12 review)
- Client credentials: "Get token" and the same status line.

### Environments and secrets

- Picker in the top bar. An editor to create, rename, delete and edit environments: variables as a table, with secret fields that save to the secret store and never come back to the browser.
- **Host lists from the UI.** Each secret shows its allowed hosts, and you can edit them. This needs a UI-only route that calls `HostBindings.set` and refuses every other actor. Never an MCP action. (STL-10 review)
- Cookie jar per collection and environment: view names, domains and expiry (never values), and clear.

### Response pane

- Status, size, and a timing bar (total, time to first byte, download).
- Tabs: Body, Headers, Cookies set.
- Body views: pretty JSON with a collapsible tree and search, raw text, image preview, HTML as source only (never rendered or run), and hex for binary.
- JSONPath filter on JSON bodies.
- Bodies over the limit show the first part and a button to save the whole file from `.stelle/cache/api/`.
- Cancel a send in progress.

### History

- Every send, newest first, searchable by URL, method, status and date.
- Open an entry as a new request. Pick two entries to see their responses side by side.

### Import and export

- Import dialog: pick a file or paste curl, see the `api_import_preview` result (what will be created and the import report), choose the target collection, then import.
- "Copy as" menu: curl (bash and PowerShell), Python httpx, Python requests, JavaScript fetch, Go net/http.

### New actions and routes

Each goes through the dispatcher with an action class, and has tests:

| Action | Does | Class | MCP |
| --- | --- | --- | --- |
| `api_create_collection`, `api_create_folder` | New collection or folder | write | yes |
| `api_rename_item`, `api_move_item` | Rename, move or reorder a request or folder | write | yes |
| `api_duplicate_request` | Copy a request with a new id | write | yes |
| `api_delete_item` | Delete a request or folder | destructive | yes |
| `api_save_environment`, `api_delete_environment` | Change or remove an environment. Secret values go to the secret store, not the file | write, destructive | yes, without secret values |
| `api_list_cookies`, `api_clear_cookies` | Cookie names and metadata, and clearing a jar | read, write | yes |
| Host list route | Set a secret's allowed hosts | `ui` only | no |
| Secret value route | Set a secret's value from the environment editor | `ui` only | no |

- Map `*_not_found` error codes to HTTP 404 in the server's status table. (STL-10 review)
- An MCP proposal for any new write action shows a readable summary in Approvals, the same as `api_save_request`'s diff.

### Tests

- Vitest for the editor state, the params and URL sync, the tree's drag and drop, and masking.
- Playwright, in Chromium and Firefox, against the test server from STL-10: create a request, send it, read the JSON; switch environments; import a Postman file; copy as curl; a secret's host list refuses a send to another host; and the PKCE flow against the fake provider, end to end in the browser.
- The secrets leak test covers the new routes and UI responses.
- Screenshots of the API view in light and dark, at 1024px and 1440px.

## 4. Out of scope

Scripts, assertions, the collection runner, GraphQL introspection, WebSocket, SSE, gRPC, response diff beyond side by side, the v0.2.0 release (STL-14). No changes to the engine's sending, import or export logic beyond what the new actions need.

## 5. Decisions (Gleb, 8 Dec 2026)

- The response pane sits below the editor by default. The toggle to put it beside stays.
- Claude can create, rename, move and delete requests and folders through MCP, each with approval, as listed in the table above.

## 6. Done when

- Every request type, body and auth type can be built, saved and sent from the UI.
- Editing one header in the UI changes one line in one file.
- A literal secret in a request file shows masked and can be moved to the secret store.
- No secret value reaches the browser: the leak test covers every new route.
- The PKCE flow completes in Playwright.
- Nothing past the window edge at 1024px.
- `docs/roadmap.md`, `docs/decisions.md` and `docs/handoffs/STL-13.md` updated, and screenshots in `docs/screenshots/`.
