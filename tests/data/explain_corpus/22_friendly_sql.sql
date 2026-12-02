SELECT
    customer_id,
    count(*) FILTER (WHERE direction = 'in') AS incoming,
    count(DISTINCT device_id) AS devices,
    list(txn_id ORDER BY ts) AS txns,
    arg_max(country, ts) AS last_country
FROM transactions
WHERE ts BETWEEN DATE '2026-03-01' AND DATE '2026-03-31'
  AND (channel = 'card' OR amount::INTEGER % 100 = 0)
  AND country ILIKE 'g%'
GROUP BY customer_id
LIMIT 10 OFFSET 20
