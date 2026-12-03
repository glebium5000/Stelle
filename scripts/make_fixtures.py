"""Build test data.

    uv run python scripts/make_fixtures.py transactions --rows 5000000 --out data/tx.parquet
    uv run python scripts/make_fixtures.py game-events --out data/game_events.parquet
    uv run python scripts/make_fixtures.py messy --out data/messy
    uv run python scripts/make_fixtures.py big-parquet --out data/big.parquet
    uv run python scripts/make_fixtures.py charts --out tests/data/charts/fixtures

big-parquet writes more than 4 GB. It's never run by the tests.
"""

import argparse
import sys
from pathlib import Path

from fixtures import big_parquet, charts, game_events, messy, transactions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Stelle's test data.")
    sub = parser.add_subparsers(dest="what", required=True)

    tx = sub.add_parser("transactions", help="card and transfer transactions with planted patterns")
    tx.add_argument("--rows", type=int, default=transactions.DEFAULT_ROWS)
    tx.add_argument("--seed", type=int, default=42)
    tx.add_argument("--out", type=Path, required=True)

    ge = sub.add_parser("game-events", help="player sessions, levels and purchases")
    ge.add_argument("--players", type=int, default=game_events.DEFAULT_PLAYERS)
    ge.add_argument("--seed", type=int, default=7)
    ge.add_argument("--out", type=Path, required=True)

    me = sub.add_parser("messy", help="awkward CSV, TSV and Excel files")
    me.add_argument("--seed", type=int, default=11)
    me.add_argument("--out", type=Path, required=True)

    bp = sub.add_parser("big-parquet", help="a Parquet file over 4 GB")
    bp.add_argument("--bytes", type=int, default=big_parquet.TARGET_BYTES)
    bp.add_argument("--seed", type=int, default=42)
    bp.add_argument("--out", type=Path, required=True)

    ch = sub.add_parser("charts", help="one small dataset per chart template, and what it draws")
    ch.add_argument("--seed", type=int, default=charts.DEFAULT_SEED)
    ch.add_argument("--out", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.what == "transactions":
        written = [transactions.generate(args.out, rows=args.rows, seed=args.seed)]
    elif args.what == "game-events":
        written = [game_events.generate(args.out, players=args.players, seed=args.seed)]
    elif args.what == "messy":
        written = messy.generate(args.out, seed=args.seed)
    elif args.what == "charts":
        written = charts.generate(args.out, seed=args.seed)
    else:
        written = [big_parquet.generate(args.out, target_bytes=args.bytes, seed=args.seed)]
    for path in written:
        print(f"{path}  {path.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
