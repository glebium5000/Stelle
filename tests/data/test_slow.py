"""Large-data checks. Marked `slow`: run them with `uv run pytest -m slow`. Never in CI."""

import random
import shutil
from pathlib import Path

import pyarrow as pa
import pytest
from fixtures import transactions

from stelle.core.jobs import JobStatus
from stelle.core.secrets import Secrets
from stelle.core.workspace import Workspace
from stelle.data.engine import DataEngine
from stelle.data.models import ImportFileIn
from stelle.data.results import ResultInfo
from tests.data.conftest import UI

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def big_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("big") / "transactions.parquet"
    return transactions.generate(path, rows=transactions.FULL_ROWS)


def _done(engine: DataEngine, sql: str) -> ResultInfo:
    job = engine.jobs.wait(engine.start_query(sql, UI).id, 600)
    assert job.status == JobStatus.DONE, job.error
    assert isinstance(job.result, ResultInfo)
    return job.result


def test_five_million_rows_in_512_mb(
    workspace: Workspace, secrets: Secrets, big_file: Path
) -> None:
    settings = workspace.load_settings()
    settings.duckdb.memory_limit = "512MB"
    data = workspace.root / "data"
    data.mkdir()
    shutil.copyfile(big_file, data / "transactions.parquet")
    engine = DataEngine(workspace, settings, secrets)
    try:
        engine.import_file(ImportFileIn(path="data/transactions.parquet", mode="link"), UI)

        grouped = _done(
            engine,
            "SELECT customer_id, device_id, count(*) AS n, sum(amount) AS total, "
            "list(txn_id ORDER BY ts) AS txns FROM transactions GROUP BY ALL",
        )
        assert grouped.total_rows > 250_000

        full = _done(engine, "SELECT * FROM transactions ORDER BY txn_id")
        assert full.total_rows == transactions.FULL_ROWS

        rng = random.Random(1)
        for offset in [0, 1, 65_535, 65_536, 4_999_990, *rng.sample(range(5_000_000), 20)]:
            before = pa.total_allocated_bytes()
            table = engine.results.page(full.id, offset, 500)
            grew = pa.total_allocated_bytes() - before
            expected = list(range(offset + 1, min(offset + 501, transactions.FULL_ROWS + 1)))
            assert table.column("txn_id").to_pylist() == expected
            # One page, not the whole 5-million-row result.
            assert grew < 50 * 1024 * 1024
            del table
    finally:
        engine.close()
