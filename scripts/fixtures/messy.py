# xlsxwriter ships without type information.
# pyright: reportUnknownMemberType=false

"""Files that are awkward to load, for the import tests.

Every file here either loads or fails with an error that names the line and
the reason. `EXPECTED` says which.
"""

import datetime as dt
import random
from pathlib import Path

import xlsxwriter  # pyright: ignore[reportMissingTypeStubs]

EXPECTED: dict[str, str] = {
    "cp1252_semicolon.csv": "loads",
    "utf16_tab.tsv": "loads",
    "utf8_bom_pipe.csv": "loads",
    "quoted_newlines.csv": "loads",
    "mixed_types.csv": "loads",
    "ragged.csv": "bad_rows",
    "multi_sheet.xlsx": "loads",
}

_CITIES = ["Zürich", "São Paulo", "Kraków", "Málaga", "Göteborg", "Besançon", "Łódź"]
_NAMES = ["Zoë", "Renée", "Jürgen", "Ångström AB", "Café Noir", "O'Brien & Sons"]


def generate(folder: Path, seed: int = 11) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    written = [
        _cp1252_semicolon(folder, rng),
        _utf16_tab(folder, rng),
        _utf8_bom_pipe(folder, rng),
        _quoted_newlines(folder, rng),
        _mixed_types(folder, rng),
        _ragged(folder, rng),
        _multi_sheet(folder, rng),
    ]
    return written


def _write(path: Path, text: str, encoding: str) -> Path:
    path.write_bytes(text.encode(encoding))
    return path


def _cp1252_semicolon(folder: Path, rng: random.Random) -> Path:
    # cp1252, not Latin-1: the euro sign is byte 0x80.
    lines = ["id;city;price;note"]
    for i in range(1, 41):
        city = rng.choice(_CITIES[:6])  # Łódź isn't in cp1252
        lines.append(
            f"{i};{city};{rng.randint(1, 999)},{rng.randint(0, 99):02d};€ {rng.randint(1, 50)}"
        )
    return _write(folder / "cp1252_semicolon.csv", "\r\n".join(lines) + "\r\n", "cp1252")


def _utf16_tab(folder: Path, rng: random.Random) -> Path:
    lines = ["customer\tcity\tvisits\tlast_seen"]
    for _ in range(30):
        day = dt.date(2026, 1, 1) + dt.timedelta(days=rng.randint(0, 300))
        lines.append(f"{rng.choice(_NAMES)}\t{rng.choice(_CITIES)}\t{rng.randint(0, 40)}\t{day}")
    # "utf-16" writes a byte order mark first.
    return _write(folder / "utf16_tab.tsv", "\n".join(lines) + "\n", "utf-16")


def _utf8_bom_pipe(folder: Path, rng: random.Random) -> Path:
    lines = ["sku|name|qty|price"]
    for i in range(25):
        lines.append(
            f"SKU-{i:04d}|{rng.choice(_NAMES)} item|{rng.randint(0, 9)}|{rng.random() * 100:.2f}"
        )
    return _write(folder / "utf8_bom_pipe.csv", "\n".join(lines) + "\n", "utf-8-sig")


def _quoted_newlines(folder: Path, rng: random.Random) -> Path:
    lines = ["ticket,subject,body,priority"]
    for i in range(20):
        body = f'Line one of {i}\nLine two says ""{rng.choice(_NAMES)}""\nLine three, with a comma'
        lines.append(f'{i},"Subject {i}","{body}",{rng.choice(["low", "high"])}')
    return _write(folder / "quoted_newlines.csv", "\n".join(lines) + "\n", "utf-8")


def _mixed_types(folder: Path, rng: random.Random) -> Path:
    lines = ["id,amount,when,flag"]
    for i in range(60):
        amount = rng.choice([str(rng.randint(1, 500)), f"{rng.random() * 10:.3f}", "n/a", ""])
        when = rng.choice(["2026-03-01", "01/03/2026", "March 3 2026", ""])
        flag = rng.choice(["true", "false", "yes", "0", "1"])
        lines.append(f"{i},{amount},{when},{flag}")
    return _write(folder / "mixed_types.csv", "\n".join(lines) + "\n", "utf-8")


def _ragged(folder: Path, rng: random.Random) -> Path:
    lines = ["id,name,score"]
    for i in range(1, 31):
        if i == 7:
            lines.append(f"{i},{rng.choice(_NAMES)},{rng.randint(0, 100)},surplus")
        elif i == 19:
            lines.append(f"{i},{rng.choice(_NAMES)}")
        else:
            lines.append(f"{i},{rng.choice(_NAMES)},{rng.randint(0, 100)}")
    return _write(folder / "ragged.csv", "\n".join(lines) + "\n", "utf-8")


RAGGED_BAD_LINES = (8, 20)
"""File lines (1-based, header is line 1) that ragged.csv gets wrong."""


def _multi_sheet(folder: Path, rng: random.Random) -> Path:
    path = folder / "multi_sheet.xlsx"
    workbook = xlsxwriter.Workbook(str(path))
    workbook.set_properties({"created": dt.datetime(2026, 1, 1)})
    head = workbook.add_format({"bold": True, "align": "center"})

    sales = workbook.add_worksheet("Sales 2026")
    # Two header rows: Region spans both, each quarter spans two columns.
    sales.merge_range(0, 0, 1, 0, "Region", head)
    sales.merge_range(0, 1, 0, 2, "Q1", head)
    sales.merge_range(0, 3, 0, 4, "Q2", head)
    for col, label in enumerate(["Revenue", "Cost", "Revenue", "Cost"], start=1):
        sales.write_string(1, col, label, head)
    for row, region in enumerate(["North", "South", "East", "West", "Central"], start=2):
        sales.write_string(row, 0, region)
        for col in range(1, 5):
            sales.write_number(row, col, rng.randint(1_000, 90_000))

    staff = workbook.add_worksheet("Staff")
    staff.write_row(0, 0, ["name", "started", "full_time", "rate"])
    for row in range(1, 9):
        staff.write_string(row, 0, rng.choice(_NAMES))
        start = dt.datetime(2020, 1, 1) + dt.timedelta(days=rng.randint(0, 2000))
        staff.write_datetime(row, 1, start, workbook.add_format({"num_format": "yyyy-mm-dd"}))
        staff.write_boolean(row, 2, rng.random() > 0.3)
        staff.write_number(row, 3, round(rng.uniform(12, 60), 2))

    notes = workbook.add_worksheet("Notes")
    notes.write_string(0, 0, "Figures are made up.")
    notes.write_string(2, 0, "topic")
    notes.write_string(2, 1, "detail")
    notes.write_row(3, 0, ["source", "generated by scripts/fixtures/messy.py"])
    workbook.close()
    return path
