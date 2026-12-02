(SELECT DISTINCT ON (customer_id) customer_id, ts, amount FROM transactions ORDER BY customer_id, ts DESC)
UNION BY NAME
SELECT customer_id, NULL AS ts, 0 AS amount FROM customers
