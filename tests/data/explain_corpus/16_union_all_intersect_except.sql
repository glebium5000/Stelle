(SELECT customer_id FROM transactions UNION ALL SELECT customer_id FROM customers)
EXCEPT
SELECT customer_id FROM customers WHERE country = 'GB'
ORDER BY customer_id
LIMIT 100
