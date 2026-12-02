SELECT customer_id, 'card' AS source FROM transactions WHERE channel = 'card'
UNION
SELECT customer_id, 'signup' FROM customers
