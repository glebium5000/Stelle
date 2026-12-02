SELECT coalesce(c.country, m.country) AS country, c.name, m.name AS merchant
FROM customers c
FULL OUTER JOIN merchants m ON c.country = m.country
