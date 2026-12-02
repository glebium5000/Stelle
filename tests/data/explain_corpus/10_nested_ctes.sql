WITH daily AS (
    SELECT customer_id, date_trunc('day', ts) AS day, sum(amount) AS spent
    FROM transactions
    GROUP BY customer_id, day
),
big_days AS (
    WITH threshold AS (SELECT 1000 AS limit_amount)
    SELECT d.* FROM daily d, threshold WHERE d.spent > threshold.limit_amount
)
SELECT customer_id, count(*) AS big_day_count
FROM big_days
GROUP BY customer_id
ORDER BY big_day_count DESC
