# pyarrow's stubs leave some return types partly unknown.
# pyright: reportUnknownMemberType=false, reportUnknownArgumentType=false

from pathlib import Path

import duckdb
import pyarrow.parquet as pq
import pytest
from fixtures import messy

from stelle.core.errors import StelleError
from stelle.data import files


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    return duckdb.connect()


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("a.csv", "csv"),
        ("a.TSV", "tsv"),
        ("a.xlsx", "excel"),
        ("a.parquet", "parquet"),
        ("a.json", "json"),
        ("a.jsonl", "ndjson"),
        ("a.ndjson", "ndjson"),
    ],
)
def test_detect_kind(name: str, kind: str) -> None:
    assert files.detect_kind(Path(name)) == kind


def test_unknown_kind() -> None:
    with pytest.raises(StelleError) as err:
        files.detect_kind(Path("a.bin"))
    assert err.value.code == "unsupported_file"


def test_default_mode() -> None:
    big = files.LINK_THRESHOLD_BYTES + 1
    assert files.default_mode("parquet", big) == "link"
    assert files.default_mode("csv", big) == "link"
    assert files.default_mode("json", big) == "import"
    assert files.default_mode("csv", 10) == "import"


@pytest.mark.parametrize(
    ("name", "encoding"),
    [
        ("cp1252_semicolon.csv", "cp1252"),
        ("utf16_tab.tsv", "utf-16"),
        ("utf8_bom_pipe.csv", "utf-8-sig"),
        ("quoted_newlines.csv", "utf-8"),
    ],
)
def test_detect_encoding(fixture_dir: Path, name: str, encoding: str) -> None:
    assert files.detect_encoding(fixture_dir / "messy" / name) == encoding


def test_latin1_fallback(tmp_path: Path) -> None:
    path = tmp_path / "x.csv"
    path.write_bytes(b"a\n\x81\n")  # undefined in cp1252
    assert files.detect_encoding(path) == "latin-1"


def test_utf8_split_across_chunks(tmp_path: Path) -> None:
    path = tmp_path / "x.csv"
    text = "a\n" + "x" * (1024 * 1024 - 3) + "é\n"
    path.write_text(text, encoding="utf-8")
    assert files.detect_encoding(path) == "utf-8"


@pytest.mark.parametrize(
    ("name", "delimiter"),
    [("cp1252_semicolon.csv", ";"), ("utf8_bom_pipe.csv", "|"), ("quoted_newlines.csv", ",")],
)
def test_sniff_delimiter(
    con: duckdb.DuckDBPyConnection, fixture_dir: Path, tmp_path: Path, name: str, delimiter: str
) -> None:
    source = fixture_dir / "messy" / name
    encoding = files.detect_encoding(source)
    path = (
        source
        if encoding.startswith("utf-8")
        else files.transcode(source, encoding, tmp_path / name)
    )
    dialect = files.sniff_csv(con, path)
    assert dialect.delimiter == delimiter
    assert dialect.header


def test_bad_rows_name_lines(con: duckdb.DuckDBPyConnection, fixture_dir: Path) -> None:
    path = fixture_dir / "messy" / "ragged.csv"
    dialect = files.sniff_csv(con, path)
    good, report = files.scan_bad_rows(con, path, dialect)
    assert good == 28
    assert report.count == 2
    assert [r.line for r in report.rows] == list(messy.RAGGED_BAD_LINES)
    assert "too many columns" in report.rows[0].reason
    assert "missing columns" in report.rows[1].reason
    assert "line 8" in report.describe("ragged.csv")


def test_bad_row_lines_count_quoted_newlines(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    path = tmp_path / "x.csv"
    path.write_text('a,b\n1,"two\nlines"\n2,ok\n3,ok,extra\n', encoding="utf-8")
    dialect = files.sniff_csv(con, path, delimiter=",")
    _, report = files.scan_bad_rows(con, path, dialect)
    assert [r.line for r in report.rows] == [5]


def test_transcode(tmp_path: Path) -> None:
    src = tmp_path / "in.csv"
    src.write_bytes("a;b\nCafé;€\n".encode("cp1252"))
    out = files.transcode(src, "cp1252", tmp_path / "out.csv")
    assert out.read_text(encoding="utf-8") == "a;b\nCafé;€\n"


def test_excel_sheets(fixture_dir: Path) -> None:
    assert files.excel_sheets(fixture_dir / "messy" / "multi_sheet.xlsx") == [
        "Sales 2026",
        "Staff",
        "Notes",
    ]


def test_excel_merged_header(fixture_dir: Path, tmp_path: Path) -> None:
    out = tmp_path / "sales.parquet"
    rows = files.excel_to_parquet(
        fixture_dir / "messy" / "multi_sheet.xlsx", "Sales 2026", out, header_row=1, header_rows=2
    )
    table = pq.read_table(out)
    assert rows == 5
    assert table.column_names == ["Region", "Q1 Revenue", "Q1 Cost", "Q2 Revenue", "Q2 Cost"]
    assert str(table.schema.field("Q1 Revenue").type) == "int64"
    assert table.column("Region").to_pylist()[0] == "North"


def test_excel_types(fixture_dir: Path, tmp_path: Path) -> None:
    out = tmp_path / "staff.parquet"
    files.excel_to_parquet(
        fixture_dir / "messy" / "multi_sheet.xlsx", "Staff", out, header_row=1, header_rows=1
    )
    schema = pq.read_schema(out)
    assert [str(schema.field(n).type) for n in schema.names] == [
        "string",
        "date32[day]",
        "bool",
        "double",
    ]


def test_excel_header_row(fixture_dir: Path, tmp_path: Path) -> None:
    out = tmp_path / "notes.parquet"
    rows = files.excel_to_parquet(
        fixture_dir / "messy" / "multi_sheet.xlsx", "Notes", out, header_row=3, header_rows=1
    )
    assert pq.read_schema(out).names == ["topic", "detail"]
    assert rows == 1


def test_excel_missing_sheet(fixture_dir: Path, tmp_path: Path) -> None:
    with pytest.raises(StelleError) as err:
        files.excel_to_parquet(
            fixture_dir / "messy" / "multi_sheet.xlsx",
            "Nope",
            tmp_path / "x.parquet",
            header_row=1,
            header_rows=1,
        )
    assert err.value.code == "source_not_found"
    assert "Sales 2026" in err.value.message


def test_not_a_spreadsheet(tmp_path: Path) -> None:
    path = tmp_path / "fake.xlsx"
    path.write_text("not a zip", encoding="utf-8")
    with pytest.raises(StelleError) as err:
        files.excel_sheets(path)
    assert err.value.code == "unsupported_file"


def test_sql_quoting() -> None:
    assert files.sql_str("it's") == "'it''s'"
    assert files.sql_ident('a"b') == '"a""b"'
