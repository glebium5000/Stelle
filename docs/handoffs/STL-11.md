# STL-11 — API import and export

Issue: #21

> **Import from Postman, Bruno, Insomnia, OpenAPI and curl, and export a request as curl or code. No OAuth, SigV4 or UI: those are STL-12 and STL-13.**

**Model:** Opus 5.5

## 1. Goal

Someone who keeps their requests in Postman, Bruno or Insomnia, or who has an OpenAPI file or a curl command, can bring them into Stelle in one step and see what didn't come across. Any request can go back out as curl or as code to paste into a project.

## 2. Context

Read first: `CLAUDE.md`, `docs/brief-api-stage1.md` (the Import and export section and the STL-11 row), `docs/architecture/api-engine.md`, `docs/architecture/security.md`, and the STL-10 entries in `docs/decisions.md`. The collection file format, variables and secret references all come from STL-10; build on them and don't change them.

STL-12 runs at the same time and also adds to `src/stelle/api/actions.py` and the `stelle api` commands. Put your code in new modules and keep your edits to those two files to added blocks, so the rebase stays small.

## 3. Scope

**Touch:** `src/stelle/api/importers/`, `src/stelle/api/exporters/`, new actions and commands, `tests/api/`, docs in section 6.

### Import

- **Postman** collection v2.1 and its environment files: folders, requests, every body type STL-10 sends, auth where STL-10 has the type, collection and environment variables.
- **Bruno** `.bru` collections: a folder of `.bru` files plus `bruno.json` and its environments. Write the parser; the format is small. Check it against Bruno's own docs.
- **Insomnia** v4 JSON and v5 YAML exports: workspaces, request groups as folders, environments, including sub-environments.
- **OpenAPI** 3.0 and 3.1, JSON or YAML: one request per operation, folders by tag, path and query parameters as variables with their examples, a request body from the first example (or one built from the schema when there's no example), and `servers` as an environment with `base_url`. Resolve local `$ref`s. Remote `$ref`s aren't fetched; list them in the report.
- **curl**: one command, as copied from a browser's dev tools or from docs, in bash or Windows cmd quoting. Method, URL, headers, `-d`, `--data-raw`, `--data-binary`, `--data-urlencode`, `-F`, `-u`, `-b`, `--compressed`, `-L`, `-k`. Unknown flags go in the report.
- Every import gives a report: what was brought in, and each thing skipped with the reason (Postman scripts, Insomnia plugins, OAuth 2.0 and SigV4 auth until STL-12 lands, remote refs, unknown curl flags).
- Anything that looks like a credential in the source (a bearer token, a password, an API key value, an `Authorization` header) is not written into the collection files. Import replaces it with `{{secret:<suggested-name>}}` and lists it in the report with the suggested name, so the person can put the value in the secret store and set its hosts. The value itself isn't stored, logged or returned anywhere.
- Import into a new collection, or into an existing one with `into`. A request whose path already exists is skipped and reported, never overwritten.
- Files over 20 MB are refused. Parse with safe loaders only.

### Export

- A request as **curl**, in bash and PowerShell quoting, and as code for **Python httpx**, **Python requests**, **JavaScript fetch** and **Go net/http**. Write the generators yourself (the brief explains why).
- Variables are resolved from the chosen environment. Secrets are never resolved: they stay as `{{secret:name}}` in the output, and the code export reads them from an environment variable with a comment saying which.
- A request with a body file uses a path relative to the workspace.

### Actions

| Action | Class |
| --- | --- |
| `api_import` (a file or a curl command into a collection; the approval lists what will be created) | write |
| `api_export_code` | read |

- `api_import` from MCP only reads files inside the workspace or allowed folders.
- Docstrings written for Claude: when to use it, what it returns, whether it asks.

### CLI

- `stelle api import <file> [--into collection] [--format auto|postman|bruno|insomnia|openapi]` and `stelle api import --curl '<command>'`
- `stelle api export <collection>/<path> --as curl|curl-ps|httpx|requests|fetch|go [--env name]`

### Fixtures

Hand-written, real-world-shaped exports in `tests/api/fixtures/import/`: one per format, each with folders, variables, several body types and an auth, plus broken ones (bad JSON, wrong version, a `$ref` loop, a missing file in a Bruno folder). No third-party data.

**Don't touch:** `src/stelle/data/`, the UI, the dispatcher, approvals and audit modules except to reuse them, the collection file format, `ci.yml`.

**Dependencies:** none expected. If you need one for OpenAPI `$ref` resolution or for splitting curl commands, check its licence on its own page and say why the standard library wasn't enough.

## 4. Acceptance criteria

- Each fixture imports with the expected requests, folders, variables and environments, and its report lists what was skipped.
- A credential in any fixture ends up as a `{{secret:...}}` reference and nowhere else: not in the files, the report, the audit log, the approval or the logs. Add these cases to the secret-leak test.
- Importing, then exporting as curl, then importing that curl gives the same request.
- The curl export of every test-server request in `tests/api/`, run with the real `curl` binary, gets the same response from the test server as Stelle's own send. Skip with a reason if `curl` isn't installed.
- The httpx and requests exports run against the test server in a subprocess and get the same response. fetch and Go are checked by parsing their output, not running it.
- Broken fixtures fail with `import_failed` and a message naming the file and the place, without quoting content.
- From an `mcp:test` actor: `api_export_code` runs, `api_import` asks and its approval lists the requests it would create.
- `uv run poe check` passes and `ci.yml` stays under 5 minutes.

## 5. Tests

One test module per importer and per exporter, the round trip, the real-curl comparison, credential handling, path refusals for MCP, dispatcher tests for both actions from each actor, and the CLI.

## 6. Finish by

Open a PR titled `STL-11: API import and export` starting with `Closes #<this issue>`, and **don't merge it**. Log decisions in `docs/decisions.md` under STL-11 (how each format maps, what's skipped, how credentials are spotted, curl quoting rules), add an Import and export section to `docs/architecture/api-engine.md`, set STL-11 to Done in `docs/roadmap.md`, and save this brief as `docs/handoffs/STL-11.md`. Run humanizer on the new docs.


---
_Generated by [Claude Code](https://claude.ai/code)_
