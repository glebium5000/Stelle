SELECT
    c.name,
    (SELECT max(t.amount) FROM transactions t WHERE t.customer_id = c.customer_id) AS biggest
FROM customers c
