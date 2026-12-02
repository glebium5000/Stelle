SELECT c.customer_id
FROM customers c
SEMI JOIN transactions t ON t.customer_id = c.customer_id
ANTI JOIN merchants m ON m.country = c.country
