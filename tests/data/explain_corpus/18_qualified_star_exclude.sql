SELECT t.* EXCLUDE (device_id, planted_pattern), c.name
FROM transactions t JOIN customers c ON c.customer_id = t.customer_id
