SELECT r.*, g.i
FROM read_parquet('data/extra.parquet') AS r, range(10) AS g(i)
WHERE g.i < 5
