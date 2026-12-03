# Core

`src/stelle/core` holds the workspace, settings, errors, the action registry, the dispatcher, the approval queue, the audit log and the secret store. HTTP routes, CLI commands and MCP tools call the core only through `Dispatcher.call(name, args, actor)`.

## Modules

| Module | What it holds |
| --- | --- |
| `workspace.py` | `Workspace.init` and `Workspace.open`, and every path inside a workspace |
| `settings.py` | The `stelle.toml` model, loaded with `tomllib` and written by a small TOML writer |
| `errors.py` | `StelleError` with a stable `code` |
| `actions.py` | `ActionRegistry`, the `@action` decorator, `ActionClass`, `Actor` and `ActionContext` |
| `dispatcher.py` | `Dispatcher`, which validates, routes, runs and audits a call |
| `approvals.py` | `ApprovalQueue` and `SessionAllowances` |
| `audit.py` | `AuditLog`: the hash-chained JSON Lines log, `verify()` and `read()` |
| `secrets.py` | `SecretStore` with keyring, env and file backends, and `Secrets.resolve()` |
| `redact.py` | `Redactor`, which scrubs secrets from anything that leaves the core |
| `builtin.py` | The actions every install has: `stelle_ping`, `approval_status` and the `stelle_note` demo |

## Registering an action

```python
from stelle.core.actions import ActionContext, AuditResult, action


@action(
    "data_query",
    action_class="read",
    input=QueryIn,
    output=QueryOut,
    summary=lambda a: f"Run: {a.sql[:80]}",
    audit=lambda a, out: AuditResult(summary={"rows": out.row_count}),
)
def data_query(ctx: ActionContext, args: QueryIn) -> QueryOut: ...
```

The function gets an `ActionContext` (workspace, settings, secrets, actor, and when the dispatcher started) and the validated input model, and returns the output model. `summary` is the line shown on the approvals screen. `audit` returns what the audit log keeps about the result: counts, status codes, file names and hashes. Without it, the log records only `status: ok`. The docstring, or a `description` argument, says what the action does and returns. MCP clients see it as the tool's description.

`registry.describe()` returns each action with its description, input schema and whether an MCP call needs approval. The server lists it at `GET /api/tools`, and the MCP bridge turns it into tools, so registering an action adds a tool.

An action reads a secret with `ctx.secrets.resolve(value)`, at the moment it needs it.

## How a call flows

1. `Actor.parse` checks the caller: `ui`, `cli` or `mcp:<client>`.
2. The registry looks up the action. An unknown name raises `action_not_found`.
3. The input model validates the arguments. Failure raises `invalid_arguments` with field names and messages only, never the rejected values.
4. The dispatcher decides whether the call runs now:

   | Actor | read | write | network | destructive |
   | --- | --- | --- | --- | --- |
   | `ui`, `cli` | runs | runs | runs | runs |
   | `mcp:*` | runs | runs if allowed for the session, else pending | runs if allowed for the session, else pending | always pending |

5. A pending call is stored as `.stelle/approvals/<id>.json` and the caller gets `Pending(status="pending", approval_id, summary)`. Nothing waits for a human.
6. A call that runs returns `Completed(status="ok", action, output)`, where `output` is the output model as JSON with secrets redacted. Errors are raised to the caller after they're audited, as a `StelleError` with the message scrubbed. An exception that isn't a `StelleError` becomes `internal_error`.
7. Every MCP call writes one audit entry, whether it ran, went pending or failed. UI and CLI calls are audited only when `[audit] log_ui_and_cli` is on. With it on, changes the UI and CLI make outside actions are audited too, through `Dispatcher.user_change` or `audit.user_change`: saving, creating, renaming and deleting a notebook (`notebook_save`, `notebook_create`, `notebook_rename`, `notebook_delete`) and setting or deleting a secret (`secret_set`, `secret_delete`, with the name only). They aren't actions, so MCP clients can't call them.

## Approvals

`approve(id, decided_by)` and `reject(id, decided_by)` accept only `ui` or `cli`. MCP clients can't decide.

Approving marks the file approved and saves it before running the action, so a second approve fails with `approval_already_decided` instead of running the action again. The result, or the error, goes into the same file. Each decision writes one audit entry with the approval id, decision, decider, time and the MCP client that asked.

`SessionAllowances` holds `write` and `network` allowances in memory on the dispatcher. Granting and revoking are audited. `destructive` and `read` can't be allowed.

## Audit log

Each line of `.stelle/audit/audit.jsonl` is canonical JSON: keys sorted, no spaces, UTF-8. `hash` is the SHA-256 of that JSON without the `hash` field, so it covers `prev_hash`. The first entry's `prev_hash` is 64 zeros.

Appends take a file lock (`audit.jsonl.lock`), so several processes can write at once. `.stelle/audit/head.json` records the entry count and the last hash. `verify()` uses it to catch lines cut off the end, and `append()` refuses to write with `audit_chain_broken` if the log is shorter than the head says.

## Secrets and redaction

Settings pick the backend: `keyring` (default), `env` (`STELLE_SECRET_<NAME>`, read-only) or `file` (Fernet with a scrypt key, salt stored in the file). `Secrets.resolve()` turns `secret:<name>` into the value and remembers it.

Before an audit entry or approval file is written, and before a result or error is returned, the redactor:

- replaces any value `resolve()` handed out with its `secret:<name>` reference;
- replaces values under keys that look like secrets (`password`, `passphrase`, `token`, `secret`, `authorization`, `api_key`, any case) with `[redacted]`, except references, booleans and nulls. Keys are split into words, and a key with the word `count`, `limit`, `max` or `min`, such as `max_tokens`, holds a number and isn't redacted. The word `tokens` counts as a credential only after a word like `access`, `refresh`, `id` or `oauth`, so `access_tokens` is redacted and `prompt_tokens` isn't;
- scrubs those values from every other string in the record, such as a summary or an error message that quotes them.

When an MCP client passes a password in plain text, the approval file holds `[redacted]` and the real arguments stay in the memory of the process that created the approval. If that process stops, approving fails with `approval_expired` and the user asks for the call again with a `secret:<name>` reference.

Results go through the redactor for every caller, including the UI and the CLI. See [security.md](security.md) for what that does and doesn't protect.
