# pyarrow's stubs leave some return types partly unknown.
# pyright: reportUnknownMemberType=false, reportUnknownArgumentType=false

import os
import time
from pathlib import Path

import pyarrow as pa
import pytest

from stelle.core.errors import StelleError
from stelle.data.results import ResultColumn, ResultStore

COLUMNS = [ResultColumn(name="n", type="BIGINT"), ResultColumn(name="s", type="VARCHAR")]


def _reader(rows: int, batch: int) -> pa.RecordBatchReader:
    schema = pa.schema([("n", pa.int64()), ("s", pa.string())])
    batches = [
        pa.record_batch(
            [
                pa.array(range(start, min(start + batch, rows))),
                pa.array([f"r{i}" for i in range(start, min(start + batch, rows))]),
            ],
            schema=schema,
        )
        for start in range(0, rows, batch)
    ]
    return pa.RecordBatchReader.from_batches(schema, batches)


@pytest.fixture
def store(tmp_path: Path) -> ResultStore:
    return ResultStore(tmp_path / "results", max_results=3, max_age_hours=1)


def test_write_and_page(store: ResultStore) -> None:
    info = store.write(_reader(1000, 64), COLUMNS)
    assert info.total_rows == 1000
    assert info.batch_starts[:3] == [0, 64, 128]
    page = store.page(info.id, 60, 10)
    assert page.column("n").to_pylist() == list(range(60, 70))
    assert store.page(info.id, 995, 50).num_rows == 5
    assert store.page(info.id, 2000, 10).num_rows == 0


@pytest.mark.parametrize("offset", [0, 1, 63, 64, 65, 500, 999])
def test_any_slice(store: ResultStore, offset: int) -> None:
    info = store.write(_reader(1000, 64), COLUMNS)
    page = store.page(info.id, offset, 130)
    expected = list(range(offset, min(offset + 130, 1000)))
    assert page.column("n").to_pylist() == expected


def test_ipc_bytes(store: ResultStore) -> None:
    info = store.write(_reader(10, 4), COLUMNS)
    data = store.page_ipc(info.id, 2, 3)
    table = pa.ipc.open_stream(data).read_all()
    assert table.column("s").to_pylist() == ["r2", "r3", "r4"]


def test_empty_result(store: ResultStore) -> None:
    info = store.write(_reader(0, 4), COLUMNS)
    assert info.total_rows == 0
    assert store.page(info.id, 0, 10).num_rows == 0


def test_check_stops_write_and_cleans_up(store: ResultStore) -> None:
    seen: list[int] = []

    def check() -> None:
        seen.append(1)
        if len(seen) > 2:
            raise RuntimeError("stop")

    with pytest.raises(RuntimeError):
        store.write(_reader(1000, 64), COLUMNS, check=check)
    assert list(store.folder.iterdir()) == []


def test_prune_by_count(store: ResultStore) -> None:
    ids = []
    for _ in range(5):
        ids.append(store.write(_reader(3, 3), COLUMNS).id)
        time.sleep(0.01)
    assert sorted(store.ids()) == sorted(ids[-3:])


def test_prune_by_age(tmp_path: Path) -> None:
    store = ResultStore(tmp_path / "r", max_results=10, max_age_hours=1)
    old = store.write(_reader(3, 3), COLUMNS)
    meta = store.folder / f"{old.id}.json"
    past = time.time() - 7200
    os.utime(meta, (past, past))
    store.prune()
    with pytest.raises(StelleError) as err:
        store.info(old.id)
    assert err.value.code == "result_not_found"


@pytest.mark.parametrize("bad", ["res_123", "../x", "res_zzzzzzzzzzzz", "res_000000000000"])
def test_unknown_ids(store: ResultStore, bad: str) -> None:
    with pytest.raises(StelleError) as err:
        store.info(bad)
    assert err.value.code == "result_not_found"
