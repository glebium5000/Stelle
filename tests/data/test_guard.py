import pytest

from stelle.core.errors import StelleError
from stelle.data.guard import check_read_only, statement_kind

READS = [
    "SELECT 1",
    "select * from t where a > 1 order by 2 limit 5",
    "WITH a AS (SELECT 1 AS x) SELECT * FROM a",
    "FROM t",
    "(SELECT 1) UNION ALL (SELECT 2)",
    "SELECT 1 EXCEPT SELECT 2",
    "VALUES (1, 2), (3, 4)",
    "DESCRIBE t",
    "DESCRIBE SELECT 1",
    "SUMMARIZE t",
    "SUMMARIZE SELECT * FROM t",
    "EXPLAIN SELECT * FROM t",
    "EXPLAIN ANALYZE SELECT count(*) FROM t",
    "EXPLAIN (FORMAT json) SELECT 1",
    "SHOW TABLES",
    "SHOW ALL TABLES",
    "SHOW DATABASES",
    "SHOW t",
    'SHOW "My Table"',
    "SELECT * FROM read_parquet('data/x.parquet')",
    "SELECT 1;",
    "SELECT 1 -- trailing comment",
]


@pytest.mark.parametrize("sql", READS)
def test_reads_pass(sql: str) -> None:
    check_read_only(sql)


REFUSED = [
    "",
    "   ;  ",
    "SELECT 1; SELECT 2",
    "SELECT 1; DROP TABLE t",
    "SELECT * INTO z FROM t",
    "WITH a AS (SELECT 1) INSERT INTO t SELECT * FROM a",
    "EXPLAIN INSERT INTO t VALUES (1)",
    "EXPLAIN ANALYZE DELETE FROM t",
    "DESCRIBE (INSERT INTO t VALUES (1))",
    "SHOW t; DROP TABLE t",
    "PRAGMA table_info('t')",
    "SELECT * FROM query('SELECT 1')",
    "SELECT * FROM query_table('t')",
    "SELECT * FROM force_checkpoint()",
    "SELECT * FROM json_execute_serialized_sql('{}')",
    "SELECT enable_profiling()",
    "SELECT setseed(0.5)",
    "SELECT * FROM duckdb_secrets()",
    "SELECT * FROM which_secret('s3://x', 's3')",
    "PIVOT t ON a USING sum(b)",
    "this is not sql at all",
]


@pytest.mark.parametrize("sql", REFUSED)
def test_refused(sql: str) -> None:
    with pytest.raises(StelleError) as err:
        check_read_only(sql)
    assert err.value.code == "query_not_read_only"


def test_message_points_to_create_table() -> None:
    with pytest.raises(StelleError) as err:
        check_read_only("CREATE TABLE x AS SELECT 1")
    assert "data_create_table" in err.value.message


def test_two_statements_message() -> None:
    with pytest.raises(StelleError) as err:
        check_read_only("SELECT 1; SELECT 2")
    assert "one statement" in err.value.message


@pytest.mark.parametrize(
    ("sql", "kind"),
    [("SELECT 1", "select"), ("EXPLAIN SELECT 1", "explain"), ("DROP TABLE t", "drop")],
)
def test_statement_kind(sql: str, kind: str) -> None:
    assert statement_kind(sql) == kind
