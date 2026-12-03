"""Write a cached result to CSV, Parquet or Excel, one batch at a time."""

# xlsxwriter ships without type information.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

import datetime as dt
import decimal
import math
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq
import xlsxwriter  # pyright: ignore[reportMissingTypeStubs]

from stelle.core.errors import StelleError

ExportFormat = Literal["csv", "parquet", "xlsx"]

EXCEL_MAX_ROWS = 1_048_575
"""Excel's row limit, less the header row."""

_FORMATS: dict[str, ExportFormat] = {".csv": "csv", ".parquet": "parquet", ".xlsx": "xlsx"}


def format_for(path: Path, given: ExportFormat | None) -> ExportFormat:
    if given is not None:
        return given
    fmt = _FORMATS.get(path.suffix.lower())
    if fmt is None:
        raise StelleError(
            "unsupported_file",
            f"Stelle can't tell which format to write from {path.name}. "
            "Use a .csv, .parquet or .xlsx name, or pass the format.",
        )
    return fmt


def write_export(
    path: Path,
    fmt: ExportFormat,
    schema: pa.Schema,
    batches: Iterable[pa.RecordBatch],
    total_rows: int,
) -> None:
    if fmt == "xlsx" and total_rows > EXCEL_MAX_ROWS:
        raise StelleError(
            "export_too_large",
            f"The result has {total_rows:,} rows and Excel holds {EXCEL_MAX_ROWS:,}. "
            "Export it as CSV or Parquet instead.",
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        if fmt == "csv":
            # Open the file here so it's closed before the rename. On Windows a
            # CSVWriter given a path can keep its handle, and the rename fails.
            with pa.OSFile(str(tmp), "wb") as sink, pacsv.CSVWriter(sink, schema) as writer:  # pyright: ignore[reportArgumentType]
                for batch in batches:
                    writer.write_batch(batch)
        elif fmt == "parquet":
            with pq.ParquetWriter(str(tmp), schema) as writer:
                for batch in batches:
                    writer.write_batch(batch)
        else:
            _write_xlsx(tmp, schema, batches)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _write_xlsx(path: Path, schema: pa.Schema, batches: Iterable[pa.RecordBatch]) -> None:
    workbook = xlsxwriter.Workbook(str(path), {"constant_memory": True, "remove_timezone": True})
    try:
        sheet = workbook.add_worksheet("result")
        bold = workbook.add_format({"bold": True})
        dates = workbook.add_format({"num_format": "yyyy-mm-dd"})
        stamps = workbook.add_format({"num_format": "yyyy-mm-dd hh:mm:ss"})
        for col, name in enumerate(schema.names):
            sheet.write_string(0, col, name, bold)
        row = 1
        for batch in batches:
            columns = [batch.column(i).to_pylist() for i in range(batch.num_columns)]
            for r in range(batch.num_rows):
                for c, values in enumerate(columns):
                    value = values[r]
                    if value is None:
                        continue
                    if isinstance(value, bool):
                        sheet.write_boolean(row, c, value)
                    elif isinstance(value, float) and not math.isfinite(value):
                        sheet.write_string(row, c, str(value))
                    elif isinstance(value, int | float):
                        sheet.write_number(row, c, value)
                    elif isinstance(value, decimal.Decimal):
                        sheet.write_number(row, c, float(value))
                    elif isinstance(value, dt.datetime):
                        sheet.write_datetime(row, c, value, stamps)
                    elif isinstance(value, dt.date):
                        sheet.write_datetime(row, c, dt.datetime.combine(value, dt.time()), dates)
                    else:
                        sheet.write_string(row, c, str(value))
                row += 1
    finally:
        workbook.close()
