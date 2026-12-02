DELETE FROM transactions WHERE amount < 0 OR customer_id IS NULL
