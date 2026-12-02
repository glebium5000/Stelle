SELECT m.name, t.txn_id
FROM transactions t
RIGHT JOIN merchants m ON m.merchant_id = t.merchant_id
