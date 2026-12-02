SELECT name
FROM customers c
WHERE EXISTS (SELECT 1 FROM transactions t WHERE t.customer_id = c.customer_id AND t.channel = 'transfer')
  AND c.country IN (SELECT country FROM merchants)
  AND c.customer_id NOT IN (1, 2, 3)
