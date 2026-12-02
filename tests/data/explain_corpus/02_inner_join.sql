SELECT c.name, t.amount
FROM transactions AS t
INNER JOIN customers AS c ON t.customer_id = c.customer_id
