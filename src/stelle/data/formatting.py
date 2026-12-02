"""Pretty-print SQL in DuckDB's dialect with sqlglot.

Formatting never changes what a statement does. The formatted SQL has to parse
back to the same tree as the original, and keep every comment. If either check
fails, the SQL comes back unchanged with a note saying why.
"""

from collections import Counter

from sqlglot import exp
from sqlglot.dialects.duckdb import DuckDB
from sqlglot.errors import ParseError, SqlglotError
from sqlglot.generators.duckdb import DuckDBGenerator
from sqlglot.tokenizer_core import Token

from stelle.data.models import FormatSqlOut


class _Generator(DuckDBGenerator):
    """DuckDB's generator, writing `x IS NOT NULL` where sqlglot would write `NOT x IS NULL`."""

    def not_sql(self, expression: exp.Not) -> str:
        child = expression.this
        if isinstance(child, exp.Is):
            return f"{self.sql(child, 'this')} IS NOT {self.sql(child, 'expression')}"
        if isinstance(child, exp.In | exp.Between):
            this = self.sql(child, "this")
            full = self.sql(child)
            keyword = " IN " if isinstance(child, exp.In) else " BETWEEN "
            if full.startswith(this + keyword):
                return f"{this} NOT{full[len(this) :]}"
        return super().not_sql(expression)


def format_sql(sql: str) -> FormatSqlOut:
    dialect = DuckDB()
    try:
        tokens = dialect.tokenize(sql)
        statements = [s for s in dialect.parser().parse(tokens, sql) if s is not None]
    except (ParseError, SqlglotError) as exc:
        return _unchanged(sql, f"Stelle couldn't parse the SQL, so it's unchanged: {_reason(exc)}")
    if not statements:
        return _unchanged(sql, "There's no statement to format.")

    generator = _Generator(pretty=True, dialect=dialect)
    try:
        parts = [generator.generate(s.copy()) for s in statements]
    except SqlglotError as exc:
        return _unchanged(sql, f"sqlglot couldn't format this statement: {_reason(exc)}")
    formatted = ";\n\n".join(parts)
    if sql.rstrip().endswith(";"):
        formatted += ";"

    try:
        new_tokens = dialect.tokenize(formatted)
        reparsed = [s for s in dialect.parser().parse(new_tokens, formatted) if s is not None]
    except (ParseError, SqlglotError):
        return _unchanged(sql, "Formatting would change the statement, so the SQL is unchanged.")
    if _comments(tokens) != _comments(new_tokens):
        return _unchanged(sql, "Formatting would drop a comment, so the SQL is unchanged.")
    if [_bare(s) for s in reparsed] != [_bare(s) for s in statements]:
        return _unchanged(sql, "Formatting would change the statement, so the SQL is unchanged.")
    return FormatSqlOut(sql=formatted, changed=formatted != sql)


def _unchanged(sql: str, note: str) -> FormatSqlOut:
    return FormatSqlOut(sql=sql, changed=False, note=note)


def _comments(tokens: list[Token]) -> Counter[str]:
    return Counter(c.strip() for t in tokens for c in t.comments if c.strip())


def _bare(statement: exp.Expr) -> str:
    """The statement without comments, for comparing two parses."""
    copy = statement.copy()
    for node in copy.walk():
        node.pop_comments()
    return copy.sql("duckdb")


def _reason(exc: Exception) -> str:
    if isinstance(exc, ParseError) and exc.errors:
        first = exc.errors[0]
        return f"{first.get('description', 'syntax error')} at line {first.get('line')}, " + (
            f"column {first.get('col')}"
        )
    lines = str(exc).strip().splitlines()
    return lines[0] if lines else type(exc).__name__
