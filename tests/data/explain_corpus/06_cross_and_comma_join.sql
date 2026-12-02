SELECT c.name, m.name
FROM customers c
CROSS JOIN merchants m, (SELECT 1 AS one) AS k
WHERE c.country = m.country
