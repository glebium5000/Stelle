SELECT u.email, count(t.txn_id) AS txns
FROM crm.public.users u
LEFT JOIN transactions t ON t.customer_id = u.id
GROUP BY u.email
HAVING count(t.txn_id) = 0
