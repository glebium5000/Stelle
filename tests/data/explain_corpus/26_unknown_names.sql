SELECT t.amount, t.nope, x.y
FROM transactions t
JOIN missing_table m ON m.id = t.customer_id
WHERE mystery > 1
