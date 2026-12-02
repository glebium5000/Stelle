SELECT c.name, t.txn_id
FROM customers c
LEFT JOIN transactions t ON t.customer_id = c.customer_id AND t.amount >= 500
