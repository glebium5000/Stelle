"""A Parquet file over 4 GB, to show queries spill to disk.

Built on request only, never in tests or CI. It's the transactions data,
uncompressed, with enough rows to pass the target size.
"""

from pathlib import Path

from fixtures._sql import connect, copy_to_parquet
from fixtures.transactions import query

TARGET_BYTES = 4_300_000_000
_SAMPLE_ROWS = 1_000_000


def generate(out: Path, target_bytes: int = TARGET_BYTES, seed: int = 42) -> Path:
    con = connect()
    try:
        # Measure a sample to work out how many rows reach the target size.
        sample = copy_to_parquet(
            con,
            query(_SAMPLE_ROWS, seed),
            out.with_suffix(".sample.parquet"),
            compression="uncompressed",
        )
        per_row = sample.stat().st_size / _SAMPLE_ROWS
        sample.unlink()
        rows = int(target_bytes / per_row * 1.05)
        return copy_to_parquet(con, query(rows, seed), out, compression="uncompressed")
    finally:
        con.close()
