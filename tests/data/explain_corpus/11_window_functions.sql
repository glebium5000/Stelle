SELECT
    txn_id,
    customer_id,
    row_number() OVER (PARTITION BY customer_id ORDER BY ts) AS nth,
    sum(amount) OVER (PARTITION BY customer_id ORDER BY ts ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS running_total,
    lag(ts) OVER w AS previous_ts,
    rank() OVER (ORDER BY amount DESC) AS amount_rank
FROM transactions
WINDOW w AS (PARTITION BY customer_id ORDER BY ts)
