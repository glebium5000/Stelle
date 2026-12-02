SELECT country, channel, count(*) AS n, avg(amount) AS average
FROM transactions
GROUP BY ALL
ORDER BY ALL
