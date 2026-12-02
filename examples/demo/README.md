# Demo workspace

A small workspace to try Stelle with: one source, `transactions`, and one notebook, `notebooks/demo.md`.

The data isn't in the repository. Build it first, from the repository root:

```sh
uv run python scripts/make_fixtures.py transactions --out examples/demo/data/transactions.parquet
```

That writes 50,000 synthetic card payments and transfers, the same every time. Add `--rows 5000000` for the full-size file.

Then start Stelle here:

```sh
uv run stelle serve --workspace examples/demo
```

Open Notebooks in the left rail, pick `demo` and press Run all.
