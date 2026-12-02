import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from stelle.core.audit import GENESIS, AuditFilter, AuditLog, entry_hash
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace

WRITER = """
import sys
from pathlib import Path
from stelle.core.audit import AuditLog
from stelle.core.workspace import Workspace

log = AuditLog(Workspace.open(Path(sys.argv[1])))
for i in range(int(sys.argv[3])):
    log.append(
        actor=sys.argv[2], tool="data_query", args={"i": i}, action_class="read",
        approval="not_required", result={"status": "ok", "rows": i},
    )
"""


def _append(log: AuditLog, n: int, actor: str = "mcp:test") -> None:
    for i in range(n):
        log.append(
            actor=actor,
            tool=f"tool_{i}",
            args={"i": i},
            action_class="read",
            approval="not_required",
            result={"status": "ok"},
        )


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines(keepends=True)


def test_chain_links(workspace: Workspace) -> None:
    log = AuditLog(workspace)
    _append(log, 3)
    entries = log.read()
    assert entries[0].prev_hash == GENESIS
    assert entries[1].prev_hash == entries[0].hash
    assert entries[2].prev_hash == entries[1].hash
    for entry in entries:
        assert entry.hash == entry_hash(entry.model_dump())
    assert log.verify().ok


def test_empty_log_verifies(workspace: Workspace) -> None:
    result = AuditLog(workspace).verify()
    assert result.ok
    assert result.entries == 0


def test_entry_fields(workspace: Workspace) -> None:
    log = AuditLog(workspace)
    entry = log.append(
        actor="mcp:claude",
        tool="pdf_extract",
        args={"path": "a.pdf"},
        action_class="read",
        approval="not_required",
        result={"status": "ok", "pages": 3},
        hashes={"a.pdf": "ab" * 32},
    )
    data = json.loads(workspace.audit_file.read_text(encoding="utf-8"))
    assert set(data) == {
        "ts",
        "actor",
        "tool",
        "args",
        "action_class",
        "approval",
        "result",
        "hashes",
        "prev_hash",
        "hash",
    }
    assert entry.timestamp.tzinfo is not None
    assert data["hashes"] == {"a.pdf": "ab" * 32}


def test_long_values_truncated(workspace: Workspace) -> None:
    log = AuditLog(workspace)
    entry = log.append(
        actor="mcp:t",
        tool="t",
        args={"sql": "x" * 5000, "ids": list(range(500))},
        action_class="read",
        approval="not_required",
        result={},
    )
    sql = entry.args["sql"]
    assert isinstance(sql, str)
    assert len(sql) < 1100
    assert sql.endswith("[4000 more characters]")
    ids = entry.args["ids"]
    assert isinstance(ids, list)
    assert len(ids) == 101


def test_two_processes_writing_at_once(workspace: Workspace) -> None:
    procs = [
        subprocess.Popen([sys.executable, "-c", WRITER, str(workspace.root), actor, "500"])
        for actor in ("mcp:one", "mcp:two")
    ]
    for proc in procs:
        assert proc.wait(timeout=120) == 0

    log = AuditLog(workspace)
    result = log.verify()
    assert result.ok, result
    assert result.entries == 1000
    entries = log.read()
    assert sum(e.actor == "mcp:one" for e in entries) == 500
    assert sum(e.actor == "mcp:two" for e in entries) == 500


N = 5


@pytest.fixture
def filled(workspace: Workspace) -> AuditLog:
    log = AuditLog(workspace)
    _append(log, N)
    return log


@pytest.mark.parametrize("line", range(1, N + 1))
def test_edited_line_is_reported(filled: AuditLog, line: int) -> None:
    lines = _lines(filled.path)
    data = json.loads(lines[line - 1])
    data["tool"] = "something_else"
    lines[line - 1] = json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n"
    filled.path.write_text("".join(lines), encoding="utf-8")

    result = filled.verify()
    assert not result.ok
    assert result.line == line
    assert result.reason is not None
    assert "changed" in result.reason


@pytest.mark.parametrize("line", range(1, N + 1))
def test_edited_and_rehashed_line_is_reported(filled: AuditLog, line: int) -> None:
    lines = _lines(filled.path)
    data = json.loads(lines[line - 1])
    data["result"] = {"status": "error"}
    data["hash"] = entry_hash(data)
    lines[line - 1] = json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n"
    filled.path.write_text("".join(lines), encoding="utf-8")

    result = filled.verify()
    assert not result.ok
    # The rewritten line is self-consistent, so the break shows on the next
    # line, or against the head file for the last line.
    assert result.line == min(line + 1, N)


@pytest.mark.parametrize("line", range(1, N + 1))
def test_deleted_line_is_reported(filled: AuditLog, line: int) -> None:
    lines = _lines(filled.path)
    del lines[line - 1]
    filled.path.write_text("".join(lines), encoding="utf-8")

    result = filled.verify()
    assert not result.ok
    assert result.line == line


@pytest.mark.parametrize("line", range(1, N))
def test_reordered_lines_are_reported(filled: AuditLog, line: int) -> None:
    lines = _lines(filled.path)
    lines[line - 1], lines[line] = lines[line], lines[line - 1]
    filled.path.write_text("".join(lines), encoding="utf-8")

    result = filled.verify()
    assert not result.ok
    assert result.line == line


def test_garbage_line_is_reported(filled: AuditLog) -> None:
    lines = _lines(filled.path)
    lines[2] = "not json\n"
    filled.path.write_text("".join(lines), encoding="utf-8")
    result = filled.verify()
    assert result.line == 3
    assert result.reason == "the line isn't valid JSON"


def test_append_refuses_after_lines_cut_from_end(filled: AuditLog) -> None:
    lines = _lines(filled.path)
    filled.path.write_text("".join(lines[:-2]), encoding="utf-8")
    with pytest.raises(StelleError) as err:
        _append(filled, 1)
    assert err.value.code == "audit_chain_broken"


def test_append_repairs_missing_head(filled: AuditLog) -> None:
    (filled.path.parent / "head.json").unlink()
    _append(filled, 1)
    result = filled.verify()
    assert result.ok
    assert result.entries == N + 1


def test_read_filters(workspace: Workspace) -> None:
    log = AuditLog(workspace)
    _append(log, 2, actor="mcp:one")
    _append(log, 1, actor="mcp:two")
    _append(log, 1, actor="ui")

    assert len(log.read()) == 4
    assert len(log.read(AuditFilter(actor="mcp"))) == 3
    assert len(log.read(AuditFilter(actor="mcp:two"))) == 1
    assert len(log.read(AuditFilter(actor="ui"))) == 1
    assert [e.actor for e in log.read(AuditFilter(tool="tool_1"))] == ["mcp:one"]

    now = datetime.now(UTC)
    assert len(log.read(AuditFilter(since=now - timedelta(minutes=1)))) == 4
    assert log.read(AuditFilter(since=now + timedelta(minutes=1))) == []
    assert log.read(AuditFilter(until=now - timedelta(minutes=1))) == []
    naive = datetime.now() + timedelta(days=1)
    assert len(log.read(AuditFilter(until=naive))) == 4
