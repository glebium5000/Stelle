"""Column profiles, computed in DuckDB.

`profile_relation` runs `SUMMARIZE` once for types, ranges, averages and
quartiles, then targeted queries per column: exact null and distinct counts,
the most common values, a 20-bin histogram for number and date columns,
outliers by the 1.5 x IQR rule, and checks on text columns. Tables over the
sampling threshold are profiled on a random sample copied into a temporary table.

The sample is Bernoulli: each row is kept with probability `sample_rows / rows`,
with a fixed seed, so it holds about `sample_rows` rows and the same table gives
the same sample. Copying it once and profiling the copy measured 3.5 times faster
than a reservoir sample of exactly `sample_rows` rows, and faster than sampling
again in every profile query (see docs/decisions.md, STL-08).

The engine decides what to profile, caches the result and runs it as a job.
"""

import contextlib
import datetime as dt
import decimal
import math
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import duckdb

from stelle.data.files import first_row, sql_ident
from stelle.data.models import (
    EXACT_DISTINCT_UP_TO,
    ColumnProfile,
    HistogramBin,
    ProfileFlag,
    ValueCount,
)

PROFILE_VERSION = 2
"""Bump when the profile's contents change, so cached profiles are rebuilt."""

SAMPLE_SEED = 42

HISTOGRAM_BINS = 20
TOP_VALUES = 10
MAX_VALUE_CHARS = 200

MOSTLY_NULL = 0.9
MOSTLY_TEXT_KIND = 0.9
ID_DISTINCT_SHARE = 0.95
ID_MIN_ROWS = 20
ID_MAX_LENGTH = 64

_NUMBER_TYPES = (
    "TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT",
    "UINTEGER", "UBIGINT", "UHUGEINT", "FLOAT", "DOUBLE", "REAL", "DECIMAL",
)  # fmt: skip
_INTEGER_TYPES = (
    "TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT",
    "UINTEGER", "UBIGINT", "UHUGEINT",
)  # fmt: skip
_DATE_TYPES = ("DATE", "TIMESTAMP", "DATETIME", "TIMESTAMPTZ")

Check = Callable[[], None]


@dataclass
class ProfiledRelation:
    columns: list[ColumnProfile]
    profiled_rows: int
    sampled: bool


def category(type_: str) -> str:
    upper = type_.upper()
    base = upper.split("(")[0].strip()
    if base in _NUMBER_TYPES:
        return "number"
    if base in ("DATE",) or base.startswith("TIMESTAMP") or base in _DATE_TYPES:
        return "date"
    if base == "VARCHAR":
        return "text"
    if base == "BOOLEAN":
        return "boolean"
    return "other"


def sample_percent(sample_rows: int, row_count: int) -> float:
    """The share of rows to keep, in percent, for a sample of about `sample_rows` rows."""
    if row_count <= 0:
        return 100.0
    return min(100.0, sample_rows * 100 / row_count)


def profile_relation(
    cur: duckdb.DuckDBPyConnection,
    relation: str,
    row_count: int,
    *,
    sample_above: int,
    sample_rows: int,
    check: Check,
) -> ProfiledRelation:
    """Profile `relation`, a quoted table name, with `row_count` rows."""
    sampled = row_count > sample_above
    temp: str | None = None
    source = relation
    try:
        if sampled:
            temp = f"stelle_profile_{secrets.token_hex(6)}"
            cur.execute(
                f"CREATE TEMP TABLE {temp} AS SELECT * FROM {relation} "
                f"USING SAMPLE {sample_percent(sample_rows, row_count)!r}% "
                f"(bernoulli, {SAMPLE_SEED})"
            )
            source = temp
            counted = first_row(cur, f"SELECT count(*) FROM {source}")
            profiled = int(counted[0]) if counted else 0
        else:
            profiled = row_count
        check()
        columns = _profile_columns(cur, source, profiled, check)
    finally:
        if temp is not None:
            with contextlib.suppress(duckdb.Error):
                cur.execute(f"DROP TABLE IF EXISTS {temp}")
    return ProfiledRelation(columns=columns, profiled_rows=profiled, sampled=sampled)


def _profile_columns(
    cur: duckdb.DuckDBPyConnection, source: str, rows: int, check: Check
) -> list[ColumnProfile]:
    summary = cur.execute(f"SUMMARIZE SELECT * FROM {source}").fetchall()
    check()
    names = [str(r[0]) for r in summary]
    counts = _counts(cur, source, names, rows)
    check()
    out: list[ColumnProfile] = []
    for row in summary:
        name, type_ = str(row[0]), str(row[1])
        kind = category(type_)
        nulls, distinct = counts[name]
        column = ColumnProfile(
            name=name,
            type=type_,
            category=kind,  # pyright: ignore[reportArgumentType]
            null_count=nulls,
            null_rate=round(nulls / rows, 6) if rows else 0.0,
            distinct_count=distinct if distinct is not None else _int(row[4]),
            distinct_approximate=distinct is None,
        )
        ident = sql_ident(name)
        non_null = rows - nulls
        if kind == "number":
            _number_stats(cur, source, ident, column, row, type_, non_null)
        elif kind == "date":
            _date_stats(cur, source, ident, column, row)
        elif kind in ("text", "boolean", "other"):
            column.min = _value(row[2])
            column.max = _value(row[3])
        column.top_values = _top_values(cur, source, ident)
        if kind == "text":
            _text_flags(cur, source, ident, column, non_null)
        _common_flags(column, non_null)
        out.append(column)
        check()
    return out


def _counts(
    cur: duckdb.DuckDBPyConnection, source: str, names: list[str], rows: int
) -> dict[str, tuple[int, int | None]]:
    """Exact null counts, and exact distinct counts up to EXACT_DISTINCT_UP_TO rows."""
    exact = rows <= EXACT_DISTINCT_UP_TO
    parts: list[str] = []
    for name in names:
        ident = sql_ident(name)
        parts.append(f"count(*) - count({ident})")
        if exact:
            parts.append(f"count(DISTINCT {ident})")
    if not parts:
        return {}
    row = first_row(cur, f"SELECT {', '.join(parts)} FROM {source}") or ()
    out: dict[str, tuple[int, int | None]] = {}
    step = 2 if exact else 1
    for i, name in enumerate(names):
        nulls = int(row[i * step])
        distinct = int(row[i * step + 1]) if exact else None
        out[name] = (nulls, distinct)
    return out


def _number_stats(
    cur: duckdb.DuckDBPyConnection,
    source: str,
    ident: str,
    column: ColumnProfile,
    summary: tuple[Any, ...],
    type_: str,
    non_null: int,
) -> None:
    integer = type_.upper().split("(")[0] in _INTEGER_TYPES
    values = [_float(v) for v in (summary[2], summary[3], summary[5], summary[6])]
    quartiles = [_float(v) for v in (summary[7], summary[8], summary[9])]
    finite = f"{ident} IS NOT NULL"
    if not all(v is None or math.isfinite(v) for v in values + quartiles):
        # Infinity or NaN: work the numbers out again on the finite values only.
        finite = f"isfinite({ident}::DOUBLE)"
        row = first_row(
            cur,
            f"SELECT min({ident}), max({ident}), avg({ident}), stddev_samp({ident}), "
            f"approx_quantile({ident}, [0.25, 0.5, 0.75]) FROM {source} WHERE {finite}",
        )
        if row is None:
            return
        values = [_float(v) for v in row[:4]]
        quartiles = [_float(v) for v in (row[4] or [None, None, None])]
    low, high, mean, std = values
    column.min = _number(low, integer)
    column.max = _number(high, integer)
    column.mean = mean
    column.std = std
    if all(q is not None for q in quartiles):
        column.quartiles = [_number(q, integer) for q in quartiles]
    if low is None or high is None:
        return
    column.histogram = _histogram(cur, source, f"{ident}::DOUBLE", finite, low, high)
    if column.histogram is not None and integer:
        for b in column.histogram:
            b.start, b.end = _number(b.start, False), _number(b.end, False)
    q1, q3 = quartiles[0], quartiles[2]
    if q1 is not None and q3 is not None:
        spread = q3 - q1
        lo_fence, hi_fence = q1 - 1.5 * spread, q3 + 1.5 * spread
        row = first_row(
            cur,
            f"SELECT count(*) FROM {source} WHERE {finite} "
            f"AND ({ident} < {lo_fence!r} OR {ident} > {hi_fence!r})",
        )
        column.outliers = int(row[0]) if row else 0
        if column.outliers:
            share = column.outliers / non_null if non_null else 0
            column.flags.append(
                ProfileFlag(
                    code="outliers",
                    reason=f"{column.outliers:,} values ({_percent(share)}) are outside "
                    f"1.5 times the interquartile range, below {_short(lo_fence)} or "
                    f"above {_short(hi_fence)}.",
                )
            )


def _date_stats(
    cur: duckdb.DuckDBPyConnection,
    source: str,
    ident: str,
    column: ColumnProfile,
    summary: tuple[Any, ...],
) -> None:
    column.min = _iso(summary[2])
    column.max = _iso(summary[3])
    quartiles = [_iso(v) for v in (summary[7], summary[8], summary[9])]
    if all(q is not None for q in quartiles):
        column.quartiles = quartiles
    row = first_row(cur, f"SELECT epoch(min({ident})), epoch(max({ident})) FROM {source}")
    if row is None or row[0] is None or row[1] is None:
        return
    low, high = float(row[0]), float(row[1])
    histogram = _histogram(cur, source, f"epoch({ident})", f"{ident} IS NOT NULL", low, high)
    if histogram is None:
        return
    is_date = column.type.upper() == "DATE"
    for b in histogram:
        b.start = _from_epoch(float(b.start), is_date)
        b.end = _from_epoch(float(b.end), is_date)
    column.histogram = histogram


def _histogram(
    cur: duckdb.DuckDBPyConnection,
    source: str,
    expression: str,
    where: str,
    low: float,
    high: float,
) -> list[HistogramBin] | None:
    if not (math.isfinite(low) and math.isfinite(high)):
        return None
    if high <= low:
        row = first_row(cur, f"SELECT count(*) FROM {source} WHERE {where}")
        return [HistogramBin(start=low, end=high, count=int(row[0]) if row else 0)]
    width = (high - low) / HISTOGRAM_BINS
    counts = dict(
        cur.execute(
            f"SELECT least(greatest(floor(({expression} - {low!r}) / {width!r}), 0), "
            f"{HISTOGRAM_BINS - 1})::INTEGER AS bin, count(*) FROM {source} WHERE {where} "
            "GROUP BY 1"
        ).fetchall()
    )
    return [
        HistogramBin(
            start=low + i * width,
            end=high if i == HISTOGRAM_BINS - 1 else low + (i + 1) * width,
            count=int(counts.get(i, 0)),
        )
        for i in range(HISTOGRAM_BINS)
    ]


def _top_values(cur: duckdb.DuckDBPyConnection, source: str, ident: str) -> list[ValueCount]:
    try:
        rows = cur.execute(
            f"SELECT {ident} AS value, count(*) AS n FROM {source} WHERE {ident} IS NOT NULL "
            f"GROUP BY 1 ORDER BY n DESC, value::VARCHAR LIMIT {TOP_VALUES}"
        ).fetchall()
    except duckdb.Error:
        return []
    return [ValueCount(value=_value(v), count=int(n)) for v, n in rows]


def _text_flags(
    cur: duckdb.DuckDBPyConnection, source: str, ident: str, column: ColumnProfile, non_null: int
) -> None:
    row = first_row(
        cur,
        f"SELECT count(*) FILTER (WHERE trim({ident}) <> ''), "
        f"count(*) FILTER (WHERE try_cast(trim({ident}) AS DOUBLE) IS NOT NULL), "
        f"count(*) FILTER (WHERE try_cast(trim({ident}) AS DATE) IS NOT NULL "
        f"OR try_cast(trim({ident}) AS TIMESTAMP) IS NOT NULL), "
        f"count(*) FILTER (WHERE NOT regexp_matches({ident}, '\\s')), "
        f"max(length({ident})) FROM {source} WHERE {ident} IS NOT NULL",
    )
    if row is None:
        return
    filled, numbers, dates, no_spaces, longest = (int(v or 0) for v in row)
    if filled:
        if numbers / filled >= MOSTLY_TEXT_KIND:
            column.flags.append(
                ProfileFlag(
                    code="numbers_as_text",
                    reason=f"{_percent(numbers / filled)} of the values are numbers "
                    "stored as text.",
                )
            )
        elif dates / filled >= MOSTLY_TEXT_KIND:
            column.flags.append(
                ProfileFlag(
                    code="dates_as_text",
                    reason=f"{_percent(dates / filled)} of the values are dates stored as text.",
                )
            )
    distinct = column.distinct_count or 0
    if (
        non_null >= ID_MIN_ROWS
        and distinct / non_null >= ID_DISTINCT_SHARE
        and no_spaces == non_null
        and longest <= ID_MAX_LENGTH
        and not any(f.code == "numbers_as_text" for f in column.flags)
    ):
        approx = "about " if column.distinct_approximate else ""
        column.flags.append(
            ProfileFlag(
                code="looks_like_id",
                reason=f"{approx}{distinct:,} distinct values in {non_null:,} rows, none with "
                "spaces: it looks like an id.",
            )
        )


def _common_flags(column: ColumnProfile, non_null: int) -> None:
    flags: list[ProfileFlag] = []
    if column.null_rate > MOSTLY_NULL:
        flags.append(
            ProfileFlag(
                code="mostly_null",
                reason=f"{_percent(column.null_rate)} of the values are null.",
            )
        )
    if column.distinct_count == 1 and non_null > 0:
        only = column.top_values[0].value if column.top_values else column.min
        shown = repr(only) if isinstance(only, str) else str(only)
        rest = ", apart from nulls" if column.null_count else ""
        flags.append(ProfileFlag(code="single_value", reason=f"Every value is {shown}{rest}."))
    column.flags = flags + column.flags


# Values


def _int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _number(value: float | None, integer: bool) -> float | int | None:
    if value is None:
        return None
    if integer and math.isfinite(value) and value == int(value):
        return int(value)
    return value


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    if len(text) > 10 and text[10] == " ":
        text = text[:10] + "T" + text[11:]
    return text


def _from_epoch(seconds: float, is_date: bool) -> str:
    moment = dt.datetime(1970, 1, 1) + dt.timedelta(seconds=seconds)
    return moment.date().isoformat() if is_date else moment.isoformat()


def _value(value: Any) -> Any:
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, str):
        return value if len(value) <= MAX_VALUE_CHARS else value[: MAX_VALUE_CHARS - 1] + "…"
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    text = str(value)
    return text if len(text) <= MAX_VALUE_CHARS else text[: MAX_VALUE_CHARS - 1] + "…"


def _percent(share: float) -> str:
    pct = share * 100
    if pct >= 99.95 and share < 1:
        return "over 99.9%"
    if 0 < pct < 0.1:
        return "under 0.1%"
    return f"{pct:.1f}%".replace(".0%", "%")


def _short(value: float) -> str:
    if value == int(value) and abs(value) < 1e15:
        return f"{int(value):,}"
    return f"{value:,.4g}" if abs(value) < 1e-3 or abs(value) >= 1e6 else f"{value:,.2f}"
