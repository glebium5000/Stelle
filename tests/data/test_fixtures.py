import hashlib
from pathlib import Path

import duckdb
from fixtures import game_events, messy, transactions
from make_fixtures import main


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_transactions_same_seed_same_file(tmp_path: Path) -> None:
    a = transactions.generate(tmp_path / "a.parquet", rows=5000, seed=3)
    b = transactions.generate(tmp_path / "b.parquet", rows=5000, seed=3)
    c = transactions.generate(tmp_path / "c.parquet", rows=5000, seed=4)
    assert _digest(a) == _digest(b)
    assert _digest(a) != _digest(c)


def test_transactions_planted_patterns(fixture_dir: Path) -> None:
    path = fixture_dir / "transactions.parquet"
    con = duckdb.connect()
    counts = dict(
        con.execute(f"SELECT planted_pattern, count(*) FROM '{path}' GROUP BY 1").fetchall()
    )
    assert counts == {
        None: 47_250,
        "burst": 1_000,
        "round_amount": 500,
        "shared_device": 750,
        "rapid_in_out": 500,
    }
    # Bursts: 20 payments by one customer within five minutes.
    [(span, customers)] = con.execute(
        f"SELECT max(ts) - min(ts), count(DISTINCT customer_id) FROM '{path}' "
        "WHERE planted_pattern = 'burst' AND txn_id <= 1000"
    ).fetchall()
    assert customers == 1
    assert span.total_seconds() <= 300
    # Every burst falls in the burst week, 2 to 9 March.
    [(first, last)] = con.execute(
        f"SELECT min(ts), max(ts) FROM '{path}' WHERE planted_pattern = 'burst'"
    ).fetchall()
    assert str(first) >= "2026-03-02" and str(last) < "2026-03-09"
    # Round amounts are 100, 500 or 1,000.
    amounts = {
        float(r[0])
        for r in con.execute(
            f"SELECT DISTINCT amount FROM '{path}' WHERE planted_pattern = 'round_amount'"
        ).fetchall()
    }
    assert amounts == {100.0, 500.0, 1000.0}
    # Shared devices: five ids, many customers each.
    [(devices, customers)] = con.execute(
        f"SELECT count(DISTINCT device_id), count(DISTINCT customer_id) FROM '{path}' "
        "WHERE planted_pattern = 'shared_device'"
    ).fetchall()
    assert devices == 5
    assert customers > 100
    # Rapid in-and-out: every 'out' follows an 'in' by the same customer within 30 minutes.
    [(pairs,)] = con.execute(
        f"""
        SELECT count(*) FROM '{path}' o JOIN '{path}' i
          ON o.customer_id = i.customer_id AND o.txn_id = i.txn_id + 1
        WHERE o.planted_pattern = 'rapid_in_out' AND o.direction = 'out' AND i.direction = 'in'
          AND o.ts - i.ts BETWEEN INTERVAL 5 MINUTE AND INTERVAL 30 MINUTE
          AND o.amount = round(i.amount * 0.98, 2)
        """
    ).fetchall()
    assert pairs == 250


def test_game_events_same_seed_same_file(tmp_path: Path) -> None:
    a = game_events.generate(tmp_path / "a.parquet", players=50)
    b = game_events.generate(tmp_path / "b.parquet", players=50)
    assert _digest(a) == _digest(b)
    con = duckdb.connect()
    kinds = {r[0] for r in con.execute(f"SELECT DISTINCT event_type FROM '{a}'").fetchall()}
    assert kinds == {
        "session_start",
        "level_start",
        "level_complete",
        "purchase",
        "ad_view",
        "session_end",
    }


def test_messy_same_seed_same_files(tmp_path: Path) -> None:
    first = messy.generate(tmp_path / "a")
    second = messy.generate(tmp_path / "b")
    assert [p.name for p in first] == sorted(messy.EXPECTED, key=[p.name for p in first].index)
    assert set(messy.EXPECTED) == {p.name for p in first}
    for a, b in zip(first, second, strict=True):
        assert _digest(a) == _digest(b), a.name


def test_command_line(tmp_path: Path) -> None:
    assert main(["transactions", "--rows", "100", "--out", str(tmp_path / "t.parquet")]) == 0
    assert main(["messy", "--out", str(tmp_path / "messy")]) == 0
    assert (tmp_path / "messy" / "ragged.csv").exists()
