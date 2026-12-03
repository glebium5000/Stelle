"""The append-only, hash-chained audit log.

Each line of `.stelle/audit/audit.jsonl` is one entry written as canonical
JSON: keys sorted, no spaces, UTF-8. Its `hash` is the SHA-256 of the
canonical JSON of the entry without the `hash` field, so it covers
`prev_hash`. The first entry's `prev_hash` is 64 zeros.

A small head file next to the log records how many entries there are and the
last hash, so cutting lines off the end is caught too.
"""

import contextlib
import hashlib
import json
import os
from collections.abc import Generator, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from filelock import FileLock
from pydantic import BaseModel, JsonValue, ValidationError

from stelle.core.errors import StelleError
from stelle.core.redact import Redactor, truncate
from stelle.core.workspace import Workspace

GENESIS = "0" * 64

AuditApproval = Literal["not_required"] | dict[str, JsonValue]


class AuditEntry(BaseModel):
    ts: str
    actor: str
    tool: str
    args: dict[str, JsonValue]
    action_class: str | None
    approval: AuditApproval
    result: dict[str, JsonValue]
    hashes: dict[str, str]
    prev_hash: str
    hash: str

    @property
    def timestamp(self) -> datetime:
        return datetime.fromisoformat(self.ts)


class VerifyResult(BaseModel):
    ok: bool
    entries: int
    line: int | None = None
    reason: str | None = None


class AuditFilter(BaseModel):
    since: datetime | None = None
    until: datetime | None = None
    tool: str | None = None
    actor: str | None = None
    """An exact actor, or `mcp` for every MCP client."""

    def matches(self, entry: AuditEntry) -> bool:
        ts = entry.timestamp
        if self.since is not None and ts < _aware(self.since):
            return False
        if self.until is not None and ts > _aware(self.until):
            return False
        if self.tool is not None and entry.tool != self.tool:
            return False
        if self.actor is not None:
            if self.actor == "mcp":
                return entry.actor.startswith("mcp:")
            return entry.actor == self.actor
        return True


def canonical_json(data: Mapping[str, JsonValue]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def entry_hash(data: Mapping[str, JsonValue]) -> str:
    body = {k: v for k, v in data.items() if k != "hash"}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


class AuditLog:
    def __init__(self, workspace: Workspace, redactor: Redactor | None = None) -> None:
        self.path = workspace.audit_file
        self._head = self.path.with_name("head.json")
        self._lock = FileLock(str(self.path) + ".lock")
        self._redactor = redactor or Redactor()

    def append(
        self,
        *,
        actor: str,
        tool: str,
        args: Mapping[str, JsonValue],
        action_class: str | None,
        approval: AuditApproval,
        result: Mapping[str, JsonValue],
        hashes: Mapping[str, str] | None = None,
        context: JsonValue = None,
    ) -> AuditEntry:
        """Redact, chain and append one entry. Safe with several processes writing at once.

        `context` is extra data to find secrets in, such as the unredacted
        arguments of an approved call. It isn't written.
        """
        # Redacted as one record, so a password under `args` is also scrubbed
        # from the result.
        record = self._redactor.redact(
            {"args": dict(args), "approval": approval, "result": dict(result)}, context
        )
        assert isinstance(record, dict)
        body: dict[str, JsonValue] = {
            "ts": now_iso(),
            "actor": actor,
            "tool": tool,
            "args": truncate(record["args"]),
            "action_class": action_class,
            "approval": record["approval"],
            "result": truncate(record["result"]),
            "hashes": dict(hashes or {}),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            count, prev = self._tail()
            body["prev_hash"] = prev
            body["hash"] = entry_hash(body)
            line = canonical_json(body) + "\n"
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fh.fileno())
            self._write_head(count + 1, body["hash"])
        return AuditEntry.model_validate(body)

    def verify(self) -> VerifyResult:
        """Walk the chain and report the first broken line, counting from 1."""
        prev = GENESIS
        count = 0
        for count, raw in enumerate(self._lines(), start=1):
            try:
                data: object = json.loads(raw)
            except json.JSONDecodeError:
                return _broken(count, "the line isn't valid JSON")
            if not isinstance(data, dict) or "hash" not in data or "prev_hash" not in data:
                return _broken(count, "the line isn't an audit entry")
            entry: dict[str, JsonValue] = data  # pyright: ignore[reportUnknownVariableType]
            if entry["prev_hash"] != prev:
                return _broken(
                    count,
                    "prev_hash doesn't match the entry before it: a line was removed, "
                    "added or moved here",
                )
            if entry_hash(entry) != entry["hash"]:
                return _broken(count, "the entry was changed after it was written")
            prev = str(entry["hash"])
        head = self._read_head()
        if head is not None:
            head_count, head_hash = head
            if count < head_count:
                return _broken(
                    count + 1,
                    f"the log ends after {count} entries but {head_count} were written: "
                    "lines were removed from the end",
                )
            if head_count > 0 and self._hash_at(head_count) != head_hash:
                return _broken(head_count, "the entry doesn't match the last recorded hash")
        return VerifyResult(ok=True, entries=count)

    def read(self, filters: AuditFilter | None = None) -> list[AuditEntry]:
        filters = filters or AuditFilter()
        entries: list[AuditEntry] = []
        for raw in self._lines():
            try:
                entry = AuditEntry.model_validate_json(raw)
            except ValidationError:
                continue
            if filters.matches(entry):
                entries.append(entry)
        return entries

    def _lines(self) -> Iterator[str]:
        if not self.path.exists():
            return
        with self.path.open(encoding="utf-8") as fh:
            for raw in fh:
                stripped = raw.rstrip("\n")
                if stripped:
                    yield stripped

    def _tail(self) -> tuple[int, str]:
        """Entry count and last hash. Trusts the head file only if it matches the log."""
        last = _last_line(self.path)
        if last is None:
            return 0, GENESIS
        last_hash = str(json.loads(last)["hash"])
        head = self._read_head()
        if head is not None and head[1] == last_hash:
            return head
        # The head is missing or behind, after a crash between the append and the
        # head write. Count the lines once to repair it, unless lines are missing.
        count = sum(1 for _ in self._lines())
        if head is not None and count < head[0]:
            raise StelleError(
                "audit_chain_broken",
                f"The audit log has {count} entries but {head[0]} were written. "
                "Run `stelle audit verify` to find the damage before anything else is logged.",
            )
        return count, last_hash

    def _hash_at(self, number: int) -> str | None:
        for count, raw in enumerate(self._lines(), start=1):
            if count == number:
                return str(json.loads(raw).get("hash"))
        return None

    def _read_head(self) -> tuple[int, str] | None:
        if not self._head.exists():
            return None
        data = json.loads(self._head.read_text(encoding="utf-8"))
        return int(data["entries"]), str(data["hash"])

    def _write_head(self, count: int, last_hash: str) -> None:
        tmp = self._head.with_name(self._head.name + ".tmp")
        tmp.write_text(json.dumps({"entries": count, "hash": last_hash}), encoding="utf-8")
        os.replace(tmp, self._head)


def _broken(line: int, reason: str) -> VerifyResult:
    return VerifyResult(ok=False, entries=line - 1, line=line, reason=reason)


def _last_line(path: Path) -> str | None:
    if not path.exists():
        return None
    with path.open("rb") as fh:
        fh.seek(0, os.SEEK_END)
        end = fh.tell()
        if end == 0:
            return None
        block = 4096
        pos = end
        data = b""
        while pos > 0:
            step = min(block, pos)
            pos -= step
            fh.seek(pos)
            data = fh.read(step) + data
            if data.rstrip(b"\n").count(b"\n") >= 1:
                break
        lines = [line for line in data.split(b"\n") if line.strip()]
        return lines[-1].decode("utf-8") if lines else None


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


@dataclass
class ChangeRecord:
    """What a change made outside the dispatcher fills in for its audit entry."""

    result: dict[str, JsonValue] = field(default_factory=dict[str, JsonValue])
    hashes: dict[str, str] = field(default_factory=dict[str, str])


@contextlib.contextmanager
def user_change(
    log: AuditLog,
    *,
    enabled: bool,
    actor: str,
    tool: str,
    args: Mapping[str, JsonValue],
    action_class: str,
) -> Generator[ChangeRecord]:
    """Audit a change the UI or CLI makes without an action, such as saving a notebook.

    These changes aren't actions, so MCP clients can't make them, and the dispatcher
    doesn't see them. With `enabled` (the `log_ui_and_cli` setting), the block's
    outcome is appended like an action's: `ok` with what the block put in
    `result` and `hashes`, or the error's code and message. Never pass a secret
    value in `args`.
    """
    record = ChangeRecord()
    try:
        yield record
    except Exception as exc:
        if enabled:
            if isinstance(exc, StelleError):
                error: dict[str, JsonValue] = {
                    "status": "error",
                    "code": exc.code,
                    "message": exc.message,
                }
            else:
                error = {
                    "status": "error",
                    "code": "internal_error",
                    "message": "Unexpected error.",
                }
            log.append(
                actor=actor,
                tool=tool,
                args=args,
                action_class=action_class,
                approval="not_required",
                result=error,
            )
        raise
    if enabled:
        log.append(
            actor=actor,
            tool=tool,
            args=args,
            action_class=action_class,
            approval="not_required",
            result={"status": "ok", **record.result},
            hashes=record.hashes,
        )
