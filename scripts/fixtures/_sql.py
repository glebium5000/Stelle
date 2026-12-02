"""Shared helpers for generators that build data in DuckDB."""

from pathlib import Path

import duckdb


def connect() -> duckdb.DuckDBPyConnection:
    # One thread keeps row order and Parquet row groups the same on every run.
    return duckdb.connect(config={"threads": 1})


def copy_to_parquet(
    con: duckdb.DuckDBPyConnection, query: str, out: Path, *, compression: str = "zstd"
) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    target = str(tmp).replace("'", "''")
    con.execute(f"COPY ({query}) TO '{target}' (FORMAT parquet, COMPRESSION {compression})")
    tmp.replace(out)
    return out


def u(seed: int, salt: int) -> str:
    """SQL for a deterministic number in [0, 1) per row `i`."""
    return f"((hash(i, {int(seed)}, {int(salt)}) % 1000000)::DOUBLE / 1000000)"


def h(seed: int, salt: int) -> str:
    """SQL for a deterministic unsigned 64-bit hash per row `i`."""
    return f"hash(i, {int(seed)}, {int(salt)})"
