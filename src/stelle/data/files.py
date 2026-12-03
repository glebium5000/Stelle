"""Reading files: kinds, encodings, CSV dialects, bad rows and Excel sheets.

Everything here builds the DuckDB expression that reads a file, or prepares a
file DuckDB can read. Running it is up to `engine.py`.
"""

import codecs
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
from python_calamine import CalamineError, CalamineWorkbook

from stelle.core.errors import StelleError
from stelle.data.sources import FileKind, OptionValue

LINK_THRESHOLD_BYTES = 100 * 1024 * 1024
"""Parquet and CSV files bigger than this are linked by default."""

MAX_BAD_ROWS_REPORTED = 20

_SUFFIXES: dict[str, FileKind] = {
    ".csv": "csv",
    ".txt": "csv",
    ".tsv": "tsv",
    ".tab": "tsv",
    ".xlsx": "excel",
    ".xlsm": "excel",
    ".xlsb": "excel",
    ".xls": "excel",
    ".ods": "excel",
    ".parquet": "parquet",
    ".pq": "parquet",
    ".json": "json",
    ".ndjson": "ndjson",
    ".jsonl": "ndjson",
}


def sql_str(value: str) -> str:
    """A SQL string literal."""
    return "'" + value.replace("'", "''") + "'"


def first_row(con: duckdb.DuckDBPyConnection, sql: str) -> tuple[Any, ...] | None:
    """Run `sql` and return its first row, reading the result to the end.

    DuckDB 2.0 refuses more work on a connection that still holds unread rows,
    so `fetchone()` alone isn't safe here.
    """
    rows = con.execute(sql).fetchall()
    return rows[0] if rows else None


def sql_ident(value: str) -> str:
    """A quoted SQL identifier."""
    return '"' + value.replace('"', '""') + '"'


def detect_kind(path: Path) -> FileKind:
    kind = _SUFFIXES.get(path.suffix.lower())
    if kind is None:
        known = ", ".join(sorted(_SUFFIXES))
        raise StelleError(
            "unsupported_file",
            f"Stelle can't tell what kind of file {path.name} is. Use one of these extensions "
            f"({known}) or pass the kind.",
        )
    return kind


def default_mode(kind: FileKind, size: int) -> str:
    if kind in ("parquet", "csv", "tsv") and size > LINK_THRESHOLD_BYTES:
        return "link"
    return "import"


def fingerprint(path: Path) -> str:
    """Size and modification time, enough to notice a linked file changed."""
    stat = path.stat()
    return f"{stat.st_size}:{stat.st_mtime_ns}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# Encodings

_SNIFF_BYTES = 8 * 1024 * 1024


def detect_encoding(path: Path) -> str:
    """Guess the file's encoding: UTF-8 (with or without BOM), UTF-16 by BOM, else cp1252.

    Small files are checked whole; for large ones the first 8 MB decide.
    """
    with path.open("rb") as handle:
        head = handle.read(4)
        if head.startswith(codecs.BOM_UTF8):
            return "utf-8-sig"
        if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return "utf-16"
        handle.seek(0)
        decoder = codecs.getincrementaldecoder("utf-8")()
        read = 0
        try:
            while chunk := handle.read(1024 * 1024):
                decoder.decode(chunk)
                read += len(chunk)
                if read >= _SNIFF_BYTES:
                    return "utf-8"
            decoder.decode(b"", final=True)
        except UnicodeDecodeError:
            pass
        else:
            return "utf-8"
        handle.seek(0)
        sample = handle.read(_SNIFF_BYTES)
    try:
        sample.decode("cp1252")
    except UnicodeDecodeError:
        return "latin-1"
    return "cp1252"


def transcode(path: Path, encoding: str, out: Path) -> Path:
    """Copy a text file to UTF-8, so DuckDB can read it without extra extensions."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    with (
        path.open("r", encoding=encoding, newline="") as src,
        tmp.open("w", encoding="utf-8", newline="") as dst,
    ):
        while chunk := src.read(1024 * 1024):
            dst.write(chunk)
    tmp.replace(out)
    return out


# CSV


@dataclass
class CsvDialect:
    delimiter: str
    quote: str
    escape: str
    header: bool
    skip: int
    columns: dict[str, str]

    def options(self) -> dict[str, OptionValue]:
        """What sources.yaml keeps, so a reload reads the file the same way."""
        options: dict[str, OptionValue] = {
            "delimiter": self.delimiter,
            "header": self.header,
            "skip": self.skip,
        }
        # An empty quote or escape means the sniffer saw none; leave it to sniff again.
        if self.quote:
            options["quote"] = self.quote
        if self.escape:
            options["escape"] = self.escape
        return options


def _sniffed(value: object) -> str:
    text = str(value)
    return "" if text == "(empty)" else text


def sniff_csv(
    con: duckdb.DuckDBPyConnection,
    path: Path,
    *,
    delimiter: str | None = None,
    quote: str | None = None,
    escape: str | None = None,
    header: bool | None = None,
    skip: int | None = None,
    full_sample: bool = False,
) -> CsvDialect:
    """Detect delimiter, quote, header and column types with DuckDB's sniffer.

    Bad rows are ignored while sniffing so a few ragged lines don't hide the dialect.
    They're reported by `scan_bad_rows`.
    """
    args = [sql_str(str(path)), "ignore_errors=true"]
    if delimiter is not None:
        args.append(f"delim={sql_str(delimiter)}")
    if quote is not None:
        args.append(f"quote={sql_str(quote)}")
    if escape is not None:
        args.append(f"escape={sql_str(escape)}")
    if header is not None:
        args.append(f"header={'true' if header else 'false'}")
    if skip is not None:
        args.append(f"skip={int(skip)}")
    if full_sample:
        args.append("sample_size=-1")
    try:
        row = first_row(
            con,
            "SELECT Delimiter, Quote, Escape, HasHeader, SkipRows, Columns "
            f"FROM sniff_csv({', '.join(args)})",
        )
    except duckdb.Error as exc:
        raise StelleError(
            "file_has_bad_rows",
            f"Stelle couldn't work out how {path.name} is laid out: {_first_line(exc)}. "
            "Pass the delimiter, or check the file is a delimited text file.",
        ) from None
    if row is None:
        raise StelleError("file_has_bad_rows", f"{path.name} is empty. Add data and try again.")
    columns_raw = cast(list[dict[str, str]], row[5])
    return CsvDialect(
        delimiter=_sniffed(row[0]),
        quote=_sniffed(row[1]),
        escape=_sniffed(row[2]),
        header=bool(row[3]),
        skip=int(row[4] or 0),
        columns={c["name"]: c["type"] for c in columns_raw},
    )


def csv_reader(
    path: Path, dialect: CsvDialect, *, skip_bad_rows: bool, rejects: bool = False
) -> str:
    """The `read_csv(...)` call that reads the file with a fixed dialect and column types."""
    columns = ", ".join(f"{sql_str(k)}: {sql_str(v)}" for k, v in dialect.columns.items())
    args = [
        sql_str(str(path)),
        "auto_detect=false",
        f"delim={sql_str(dialect.delimiter)}",
        f"quote={sql_str(dialect.quote)}",
        f"escape={sql_str(dialect.escape)}",
        f"header={'true' if dialect.header else 'false'}",
        f"skip={dialect.skip}",
        f"columns={{{columns}}}",
    ]
    if rejects:
        args += [
            "store_rejects=true",
            "rejects_table='stelle_rejects'",
            "rejects_scan='stelle_scans'",
        ]
    elif skip_bad_rows:
        args.append("ignore_errors=true")
    return f"read_csv({', '.join(args)})"


@dataclass
class BadRow:
    line: int
    reason: str
    column: str | None
    text: str | None


@dataclass
class BadRowReport:
    count: int
    rows: list[BadRow]

    def describe(self, file_name: str) -> str:
        shown = "; ".join(
            f"line {r.line}: {r.reason}" + (f" (column {r.column})" if r.column else "")
            for r in self.rows[:5]
        )
        more = f" and {self.count - 5} more" if self.count > 5 else ""
        return f"{file_name} has {self.count} bad row(s): {shown}{more}"


def scan_bad_rows(
    con: duckdb.DuckDBPyConnection, path: Path, dialect: CsvDialect
) -> tuple[int, BadRowReport]:
    """Read the whole file once, counting good rows and collecting bad ones with line numbers."""
    reader = csv_reader(path, dialect, skip_bad_rows=False, rejects=True)
    try:
        row = first_row(con, f"SELECT count(*) FROM {reader}")
        rejected = con.execute(
            "SELECT line_byte_position, line, column_name, error_type, error_message, csv_line "
            "FROM stelle_rejects ORDER BY line_byte_position"
        ).fetchall()
    except duckdb.Error as exc:
        raise StelleError(
            "file_has_bad_rows",
            f"Stelle couldn't read {path.name}: {_first_line(exc)}. Check the file and try again.",
        ) from None
    finally:
        for table in ("stelle_rejects", "stelle_scans"):
            con.execute(f"DROP TABLE IF EXISTS temp.{table}")
    good = int(row[0]) if row else 0
    # DuckDB reports each bad row once per error; keep the first error per line.
    seen: dict[int, tuple[Any, ...]] = {}
    for r in rejected:
        seen.setdefault(int(r[0]) if r[0] is not None else -int(r[1]), r)
    unique = list(seen.values())
    lines = _physical_lines(
        path, [int(r[0]) for r in unique[:MAX_BAD_ROWS_REPORTED] if r[0] is not None]
    )
    rows: list[BadRow] = []
    for r in unique[:MAX_BAD_ROWS_REPORTED]:
        line = lines.get(int(r[0])) if r[0] is not None else int(r[1])
        rows.append(
            BadRow(
                line=line or int(r[1]),
                reason=f"{str(r[3]).lower()}: {r[4]}",
                column=r[2],
                text=(str(r[5])[:200] if r[5] is not None else None),
            )
        )
    return good, BadRowReport(count=len(unique), rows=rows)


def _physical_lines(path: Path, positions: list[int]) -> dict[int, int]:
    """Map byte offsets to 1-based line numbers in the file as a text editor shows them."""
    wanted = sorted(set(positions))
    found: dict[int, int] = {}
    if not wanted:
        return found
    line = 1
    offset = 0
    index = 0
    with path.open("rb") as handle:
        while index < len(wanted) and (chunk := handle.read(1024 * 1024)):
            start = 0
            while index < len(wanted) and wanted[index] < offset + len(chunk):
                end = wanted[index] - offset
                line += chunk.count(b"\n", start, end)
                start = end
                found[wanted[index]] = line
                index += 1
            line += chunk.count(b"\n", start)
            offset += len(chunk)
    return found


# Other readers


def parquet_reader(path: Path) -> str:
    return f"read_parquet({sql_str(str(path))})"


def json_reader(path: Path, kind: FileKind) -> str:
    fmt = "newline_delimited" if kind == "ndjson" else "auto"
    return f"read_json({sql_str(str(path))}, format={sql_str(fmt)})"


# Excel


def _workbook(path: Path) -> CalamineWorkbook:
    return CalamineWorkbook.from_path(str(path))  # pyright: ignore[reportUnknownMemberType]


EXCEL_MEMORY_BYTES = 4 * 1024**3
"""How much memory the process that reads a spreadsheet may use, on Linux and macOS."""

EXCEL_TIMEOUT_SECONDS = 600


def excel_sheets(path: Path) -> list[str]:
    """The sheet names of a spreadsheet, read in a separate process (see `_in_child`)."""
    names = _in_child({"op": "sheets", "path": str(path)}, path)
    return [str(n) for n in cast(list[Any], names)]


def excel_to_parquet(
    path: Path, sheet: str, out: Path, *, header_row: int, header_rows: int
) -> int:
    """Convert one sheet to Parquet so DuckDB can read it. Returns the number of data rows.

    `header_row` is the 1-based row holding the column names. With `header_rows` above 1,
    names from stacked header rows are joined, and merged cells fill every column they span.
    The work happens in a separate process (see `_in_child`).
    """
    request = {
        "op": "convert",
        "path": str(path),
        "sheet": sheet,
        "out": str(out),
        "header_row": header_row,
        "header_rows": header_rows,
    }
    return int(cast(int, _in_child(request, path)))


def _in_child(request: dict[str, Any], path: Path) -> object:
    """Run one spreadsheet request in `stelle.data.excel_child` and return its answer.

    The spreadsheet library builds each sheet as one block of cells from the first
    to the last. A few kilobytes of file with one cell far away, or a file that
    unpacks to gigabytes, can ask for more memory than the machine has, and the
    library then ends the whole process. In a child process, that ends the child
    and the server carries on. On Linux and macOS the child also has a memory cap.
    """
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-m", "stelle.data.excel_child"],
            input=json.dumps({**request, "memory_bytes": EXCEL_MEMORY_BYTES}).encode("utf-8"),
            capture_output=True,
            timeout=EXCEL_TIMEOUT_SECONDS,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise StelleError(
            "unsupported_file",
            f"Reading {path.name} took longer than {EXCEL_TIMEOUT_SECONDS // 60} minutes, "
            "so Stelle stopped. Save the sheet as CSV and import that instead.",
        ) from None
    try:
        answer = json.loads(result.stdout.decode("utf-8"))
    except ValueError:
        answer = None
    if isinstance(answer, dict):
        reply = cast(dict[str, Any], answer)
        if "ok" in reply:
            return reply["ok"]
        error = cast(dict[str, str], reply.get("error") or {})
        if error.get("code"):
            raise StelleError(error["code"], error.get("message", ""))  # pyright: ignore[reportArgumentType]
    raise StelleError(
        "unsupported_file",
        f"Stelle couldn't read {path.name}: it needed more memory than a spreadsheet is "
        "allowed. A sheet with cells very far apart, or a file that unpacks to a huge "
        "size, does this. Save the sheet as CSV and import that instead.",
    )


def read_excel_sheets(path: Path) -> list[str]:
    """In this process. Only `stelle.data.excel_child` calls it."""
    try:
        with _workbook(path) as workbook:
            return list(workbook.sheet_names)
    except (CalamineError, OSError, ValueError) as exc:
        raise StelleError(
            "unsupported_file",
            f"Stelle couldn't open {path.name} as a spreadsheet ({exc}). "
            "Check it opens in a spreadsheet app.",
        ) from None


def convert_excel_sheet(
    path: Path, sheet: str, out: Path, *, header_row: int, header_rows: int
) -> int:
    """In this process. Only `stelle.data.excel_child` calls it."""
    try:
        with _workbook(path) as workbook:
            if sheet not in workbook.sheet_names:
                raise StelleError(
                    "source_not_found",
                    f"{path.name} has no sheet called {sheet!r}. "
                    f"Its sheets are: {', '.join(workbook.sheet_names)}.",
                )
            data = workbook.get_sheet_by_name(sheet)
            rows: list[list[Any]] = data.to_python(skip_empty_area=False)
            merged = data.merged_cell_ranges or []
    except (CalamineError, OSError, ValueError) as exc:
        raise StelleError(
            "unsupported_file",
            f"Stelle couldn't read sheet {sheet!r} of {path.name} ({exc}).",
        ) from None

    top = header_row - 1
    header_block = [list(r) for r in rows[top : top + header_rows]]
    width = max((len(r) for r in rows), default=0)
    for r in header_block:
        r.extend([""] * (width - len(r)))
    for (r0, c0), (r1, c1) in merged:
        if r0 < top or r0 >= top + header_rows:
            continue
        value = header_block[r0 - top][c0]
        for rr in range(r0, min(r1, top + header_rows - 1) + 1):
            for cc in range(c0, c1 + 1):
                if cc < width:
                    header_block[rr - top][cc] = value
    names = _column_names(header_block, width)

    body = rows[top + header_rows :]
    while body and all(_blank(v) for v in body[-1]):
        body.pop()
    columns: list[pa.Array[Any]] = []
    for i in range(width):
        values = [r[i] if i < len(r) else None for r in body]
        columns.append(_arrow_column([None if _blank(v) else v for v in values]))
    table = pa.Table.from_arrays(columns, names=names) if width else pa.Table.from_pylist([])
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    pq.write_table(table, tmp)  # pyright: ignore[reportUnknownMemberType]
    os.replace(tmp, out)
    return len(body)


def _array(values: list[Any], type: pa.DataType) -> "pa.Array[Any]":
    return pa.array(values, type=type)  # pyright: ignore[reportUnknownMemberType]


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _column_names(header_block: list[list[Any]], width: int) -> list[str]:
    names: list[str] = []
    used: set[str] = set()
    for c in range(width):
        parts: list[str] = []
        for r in header_block:
            text = _cell_text(r[c]).strip()
            if text and text not in parts:
                parts.append(text)
        name = " ".join(parts) or f"column_{c + 1}"
        base, n = name, 2
        while name.lower() in used:
            name = f"{base}_{n}"
            n += 1
        used.add(name.lower())
        names.append(name)
    return names


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _arrow_column(values: list[Any]) -> "pa.Array[Any]":
    present = [v for v in values if v is not None]
    kinds = {_value_kind(v) for v in present}
    if not kinds:
        return _array(values, type=pa.string())
    if kinds == {"bool"}:
        return _array(values, type=pa.bool_())
    whole = kinds <= {"int", "float"} and all(float(v).is_integer() for v in present)
    if whole and all(-(2**63) <= int(v) < 2**63 for v in present):
        return _array([None if v is None else int(v) for v in values], type=pa.int64())
    if kinds <= {"int", "float"}:
        return _array([None if v is None else float(v) for v in values], type=pa.float64())
    if kinds == {"date"}:
        return _array(values, type=pa.date32())
    if kinds <= {"date", "datetime"}:
        return _array(
            [
                None
                if v is None
                else v
                if isinstance(v, dt.datetime)
                else dt.datetime.combine(v, dt.time())
                for v in values
            ],
            type=pa.timestamp("us"),
        )
    if kinds == {"time"}:
        return _array(values, type=pa.time64("us"))
    if kinds == {"duration"}:
        return _array(values, type=pa.duration("us"))
    return _array([None if v is None else _cell_text(v) for v in values], type=pa.string())


def _value_kind(value: object) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, dt.datetime):
        return "datetime"
    if isinstance(value, dt.date):
        return "date"
    if isinstance(value, dt.time):
        return "time"
    if isinstance(value, dt.timedelta):
        return "duration"
    return "str"


def _first_line(exc: BaseException) -> str:
    text = str(exc).strip().splitlines()
    return text[0] if text else type(exc).__name__
