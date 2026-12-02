SELECT
    txn_id,
    CASE WHEN amount >= 1000 THEN 'large' WHEN amount >= 100 THEN 'medium' ELSE 'small' END AS size,
    CAST(ts AS DATE) AS day,
    amount * 1.2 AS amount_with_tax
FROM transactions
WHERE country <> 'GB' AND device_id LIKE 'dev_shared_%' AND merchant_id IS NOT NULL
