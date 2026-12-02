FROM transactions
SELECT customer_id, sum(amount) AS total
GROUP BY customer_id
HAVING total > 100 AND count(*) >= 3
