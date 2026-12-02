CREATE OR REPLACE TABLE big_spenders AS
SELECT customer_id, sum(amount) AS total
FROM transactions
GROUP BY customer_id
HAVING sum(amount) > 50000
