"""Synthetic card and transfer transactions with planted patterns.

Every block of 1,000 rows holds the same mix:

- rows 0-19: a burst, 20 card payments by one customer 15 seconds apart, all
  bursts falling in the burst week of 2 to 9 March;
- rows 20-29: round amounts of 100, 500 or 1,000;
- rows 30-44: shared devices, five device ids used by many customers;
- rows 45-54: rapid in-and-out, a transfer in followed within 30 minutes by a
  transfer out of 98% of it, by the same customer;
- the rest: ordinary card payments and transfers.

`planted_pattern` names the pattern for each planted row and is null otherwise,
so later features can be checked against it. Bursts and round amounts also show
up in a profile: the burst week is the busiest bin of the `ts` histogram, and the
three round amounts are the most common values of `amount`.
"""

from pathlib import Path

from fixtures._sql import connect, copy_to_parquet, h, u

DEFAULT_ROWS = 50_000
FULL_ROWS = 5_000_000
COUNTRIES = ["GB", "DE", "FR", "ES", "IT", "NL", "PL", "SE", "US", "BR", "NG", "IN"]
BURST_WEEK_START = 60 * 86_400
"""Seconds from the start of the year to 2 March, when the burst week starts."""
BURST_WEEK_SECONDS = 7 * 86_400


def query(rows: int, seed: int) -> str:
    customers = max(100, rows // 20)
    countries = "[" + ", ".join(f"'{c}'" for c in COUNTRIES) + "]"
    s = int(seed)
    return f"""
WITH base AS (
    SELECT
        i,
        i // 1000 AS block,
        i % 1000 AS pos,
        CASE
            WHEN i % 1000 < 20 THEN 'burst'
            WHEN i % 1000 < 30 THEN 'round_amount'
            WHEN i % 1000 < 45 THEN 'shared_device'
            WHEN i % 1000 < 55 THEN 'rapid_in_out'
        END AS planted_pattern
    FROM range({int(rows)}) t(i)
),
shaped AS (
    SELECT
        i,
        planted_pattern,
        CASE
            WHEN planted_pattern = 'burst' THEN 1 + hash(block, {s}, 9) % {customers}
            WHEN planted_pattern = 'rapid_in_out'
                THEN 1 + hash(block, (pos - 45) // 2, {s}, 11) % {customers}
            ELSE 1 + {h(s, 2)} % {customers}
        END AS customer_id,
        CASE
            WHEN planted_pattern = 'burst'
                THEN {BURST_WEEK_START} + hash(block, {s}, 10) % {BURST_WEEK_SECONDS - 300}
                    + (pos * 15)
            WHEN planted_pattern = 'rapid_in_out'
                THEN hash(block, (pos - 45) // 2, {s}, 12) % 31000000
                    + CASE WHEN (pos - 45) % 2 = 1
                        THEN 300 + hash(block, pos, {s}, 13) % 1500 ELSE 0 END
            ELSE {h(s, 1)} % 31536000
        END AS second_of_year,
        CASE
            WHEN planted_pattern = 'burst' THEN 'card'
            WHEN planted_pattern = 'rapid_in_out' THEN 'transfer'
            WHEN {u(s, 5)} < 0.8 THEN 'card'
            ELSE 'transfer'
        END AS channel,
        CASE
            WHEN planted_pattern = 'rapid_in_out' THEN
                CASE WHEN (pos - 45) % 2 = 0 THEN 'in' ELSE 'out' END
            WHEN planted_pattern = 'burst' THEN 'out'
            WHEN {u(s, 5)} < 0.8 THEN 'out'
            WHEN {u(s, 6)} < 0.5 THEN 'in'
            ELSE 'out'
        END AS direction,
        CASE
            WHEN planted_pattern = 'round_amount'
                THEN [100.0, 500.0, 1000.0][1 + ({h(s, 3)} % 3)::INTEGER]
            WHEN planted_pattern = 'rapid_in_out' THEN
                (1000 + hash(block, (pos - 45) // 2, {s}, 14) % 9000)
                * CASE WHEN (pos - 45) % 2 = 0 THEN 1.0 ELSE 0.98 END
            ELSE exp({u(s, 3)} * 6.5)
        END AS raw_amount,
        CASE
            WHEN planted_pattern = 'shared_device' THEN 'dev_shared_' || ({h(s, 4)} % 5)
        END AS shared_device,
        {countries}[1 + ({h(s, 7)} % {len(COUNTRIES)})::INTEGER] AS country,
        1 + {h(s, 8)} % 2000 AS merchant_pick,
        1 + {h(s, 15)} % {customers} AS counterparty_pick
    FROM base
)
SELECT
    i + 1 AS txn_id,
    TIMESTAMP '2026-01-01' + to_seconds(second_of_year::BIGINT) AS ts,
    customer_id::INTEGER AS customer_id,
    CASE WHEN channel = 'card' THEN merchant_pick::INTEGER END AS merchant_id,
    CASE WHEN channel = 'transfer' THEN counterparty_pick::INTEGER END AS counterparty_id,
    channel,
    direction,
    round(raw_amount, 2)::DECIMAL(12, 2) AS amount,
    CASE country WHEN 'GB' THEN 'GBP' WHEN 'US' THEN 'USD' WHEN 'BR' THEN 'BRL'
        WHEN 'NG' THEN 'NGN' WHEN 'IN' THEN 'INR' WHEN 'PL' THEN 'PLN' WHEN 'SE' THEN 'SEK'
        ELSE 'EUR' END AS currency,
    country,
    coalesce(shared_device, 'dev_' || customer_id) AS device_id,
    planted_pattern
FROM shaped
ORDER BY ts, txn_id
"""


def generate(out: Path, rows: int = DEFAULT_ROWS, seed: int = 42) -> Path:
    """Write `rows` transactions to a Parquet file."""
    con = connect()
    try:
        return copy_to_parquet(con, query(rows, seed), out)
    finally:
        con.close()
