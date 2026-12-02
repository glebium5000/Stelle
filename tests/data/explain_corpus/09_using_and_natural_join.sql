SELECT customer_id, c.name, m.name
FROM transactions
JOIN customers c USING (customer_id)
NATURAL JOIN merchants m
