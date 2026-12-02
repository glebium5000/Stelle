INSERT INTO customers
SELECT DISTINCT customer_id, 'unknown', country FROM transactions
