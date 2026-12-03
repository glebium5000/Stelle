"""Reads a spreadsheet in its own process, for `stelle.data.files`.

Takes one JSON request on stdin and writes one JSON answer to stdout:
`{"ok": ...}` or `{"error": {"code": ..., "message": ...}}`. If the
spreadsheet library runs out of memory it ends this process, and the caller
reports that instead.
"""

import contextlib
import json
import sys
from pathlib import Path
from typing import Any


def _cap_memory(limit: int) -> None:
    if sys.platform == "win32":
        return
    import resource

    # macOS may refuse it. Running in a child still keeps the server safe.
    with contextlib.suppress(ValueError, OSError):
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


def main() -> None:
    request: dict[str, Any] = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    _cap_memory(int(request["memory_bytes"]))

    from stelle.core.errors import StelleError
    from stelle.data import files

    path = Path(request["path"])
    try:
        if request["op"] == "sheets":
            answer: dict[str, Any] | None = {"ok": files.read_excel_sheets(path)}
        else:
            rows = files.convert_excel_sheet(
                path,
                request["sheet"],
                Path(request["out"]),
                header_row=int(request["header_row"]),
                header_rows=int(request["header_rows"]),
            )
            answer = {"ok": rows}
    except StelleError as exc:
        answer = {"error": {"code": exc.code, "message": exc.message}}
    except MemoryError:
        answer = None
    if answer is not None:
        sys.stdout.write(json.dumps(answer))
        sys.stdout.flush()


if __name__ == "__main__":
    main()
