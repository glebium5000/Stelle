SELECT customer_id, txn_id, amount
FROM transactions
QUALIFY row_number() OVER (PARTITION BY customer_id ORDER BY amount DESC) = 1
