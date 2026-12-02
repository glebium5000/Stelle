SELECT s.country, s.total
FROM (
    SELECT country, sum(amount) AS total
    FROM transactions
    GROUP BY country
) AS s
WHERE s.total > 10000
ORDER BY s.total DESC
