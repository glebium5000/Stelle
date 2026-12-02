"""What tables and columns a workspace has, for explain and the schema browser.

The engine builds a `Catalog` from DuckDB's own catalog functions on the
read-only instance. Explain takes one as an argument, so it can be tested
without a workspace.
"""

from dataclasses import dataclass, field
from typing import Any

import duckdb


@dataclass
class CatalogTable:
    database: str
    schema: str
    name: str
    type: str = "table"
    columns: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    """Column names and DuckDB types, in table order."""

    source: str | None = None
    """The workspace source the table belongs to, if any."""

    source_kind: str | None = None
    """csv, parquet, postgres, table and so on: the source's kind."""

    description: str | None = None
    """Where the data comes from, in a few words: `the linked Parquet file data/tx.parquet`."""

    attached: bool = False
    """True for tables in an attached database, which SQL names as database.schema.table."""

    @property
    def sql_name(self) -> str:
        """The name to use in SQL: plain for workspace tables, qualified for attached ones."""
        if self.attached:
            return f"{self.database}.{self.schema}.{self.name}"
        if self.schema != "main":
            return f"{self.schema}.{self.name}"
        return self.name

    def column_names(self) -> list[str]:
        return [name for name, _ in self.columns]

    def has_column(self, name: str) -> bool:
        lowered = name.lower()
        return any(c.lower() == lowered for c, _ in self.columns)


@dataclass
class Catalog:
    default_database: str
    tables: list[CatalogTable] = field(default_factory=list[CatalogTable])

    def find(
        self, name: str, db: str | None = None, catalog: str | None = None
    ) -> CatalogTable | None:
        """The table a name refers to, the way DuckDB resolves it, ignoring case."""
        lname = name.lower()
        ldb = db.lower() if db else None
        lcat = catalog.lower() if catalog else None
        matches: list[CatalogTable] = []
        for table in self.tables:
            if table.name.lower() != lname:
                continue
            database, schema = table.database.lower(), table.schema.lower()
            if lcat is not None:
                if database == lcat and schema == (ldb or "main"):
                    matches.append(table)
            elif ldb is not None:
                # `x.y` is schema.table in the default database, or database.table with
                # the database's default schema.
                in_default = database == self.default_database.lower() and schema == ldb
                in_database = database == ldb and schema == "main"
                if in_default or in_database:
                    matches.append(table)
            elif database == self.default_database.lower() and schema == "main":
                matches.append(table)
        return matches[0] if matches else None

    def sqlglot_schema(self) -> dict[str, Any]:
        """A nested mapping of catalog, schema, table and columns for sqlglot's `qualify`."""
        out: dict[str, Any] = {}
        for table in self.tables:
            columns = {name: _sqlglot_type(type_) for name, type_ in table.columns}
            out.setdefault(table.database, {}).setdefault(table.schema, {})[table.name] = columns
        return out


def _sqlglot_type(type_: str) -> str:
    """Types sqlglot can parse. Explain needs column names, not exact types."""
    simple = type_.split("(")[0].strip().upper()
    if not simple or not simple.replace(" ", "").isalnum() or "[" in type_:
        return "UNKNOWN"
    return simple


def read_catalog(con: duckdb.DuckDBPyConnection) -> Catalog:
    """Every table and view DuckDB can see, with columns. The engine adds source details."""
    row = con.execute("SELECT current_database()").fetchone()
    default = str(row[0]) if row else "memory"
    tables: dict[tuple[str, str, str], CatalogTable] = {}
    for database, schema, name, kind in con.execute(
        "SELECT database_name, schema_name, table_name, 'table' FROM duckdb_tables() "
        "WHERE NOT temporary AND NOT internal "
        "UNION ALL SELECT database_name, schema_name, view_name, 'view' FROM duckdb_views() "
        "WHERE NOT temporary AND NOT internal "
        "ORDER BY 1, 2, 3"
    ).fetchall():
        key = (str(database).lower(), str(schema).lower(), str(name).lower())
        tables[key] = CatalogTable(
            database=str(database),
            schema=str(schema),
            name=str(name),
            type=str(kind),
            attached=str(database).lower() != default.lower(),
        )
    for database, schema, name, column, type_ in con.execute(
        "SELECT database_name, schema_name, table_name, column_name, data_type "
        "FROM duckdb_columns() WHERE NOT internal ORDER BY database_name, schema_name, "
        "table_name, column_index"
    ).fetchall():
        key = (str(database).lower(), str(schema).lower(), str(name).lower())
        table = tables.get(key)
        if table is not None:
            table.columns.append((str(column), str(type_)))
    return Catalog(default_database=default, tables=list(tables.values()))
