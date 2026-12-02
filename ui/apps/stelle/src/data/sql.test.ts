import { describe, expect, test } from "vitest";
import {
  canWrap,
  errorRange,
  filterSql,
  sqlToRun,
  statementAt,
  statements,
  wrapQuery,
} from "./sql";

describe("statements", () => {
  const text = "SELECT 1;\n\nSELECT ';' AS semi -- not a ; split\n;\n/* ; */ SELECT \"a;b\" FROM t";

  test("split on semicolons outside strings, identifiers and comments", () => {
    expect(statements(text).map((s) => s.sql)).toEqual([
      "SELECT 1",
      "SELECT ';' AS semi -- not a ; split",
      '/* ; */ SELECT "a;b" FROM t',
    ]);
  });

  test("the cursor picks the statement it's in", () => {
    expect(statementAt(text, 3)?.sql).toBe("SELECT 1");
    expect(statementAt(text, text.indexOf("semi"))?.sql).toContain("AS semi");
    expect(statementAt(text, text.length)?.sql).toContain('"a;b"');
  });

  test("a cursor right after a semicolon belongs to the statement before it", () => {
    expect(statementAt(text, text.indexOf(";") + 1)?.sql).toBe("SELECT 1");
  });

  test("spans point back into the text", () => {
    const span = statementAt(text, text.length);
    expect(span && text.slice(span.from, span.to)).toBe(span?.sql);
  });

  test("an empty editor runs nothing", () => {
    expect(statementAt("  \n -- just a note\n", 0)).toBeNull();
  });
});

test("a selection runs as it is, without a trailing semicolon", () => {
  const text = "SELECT 1;\nSELECT 2;";
  expect(sqlToRun(text, 10, text.length)?.sql).toBe("SELECT 2");
  expect(sqlToRun(text, 2, 2)?.sql).toBe("SELECT 1");
});

test("only queries that return rows get wrapped", () => {
  expect(canWrap("select * from t")).toBe(true);
  expect(canWrap("-- top 10\nWITH x AS (SELECT 1) SELECT * FROM x")).toBe(true);
  expect(canWrap("FROM t")).toBe(true);
  expect(canWrap("(SELECT 1) UNION (SELECT 2)")).toBe(true);
  expect(canWrap("DESCRIBE t")).toBe(false);
  expect(canWrap("SUMMARIZE t")).toBe(false);
  expect(canWrap("SHOW TABLES")).toBe(false);
});

describe("wrapQuery", () => {
  test("leaves the query alone with no sort or filter", () => {
    expect(wrapQuery("SELECT 1;", [], [])).toBe("SELECT 1;");
  });

  test("sorts the whole result by column position", () => {
    expect(
      wrapQuery(
        "SELECT a, b FROM t;",
        [
          { column: 1, desc: true },
          { column: 0, desc: false },
        ],
        [],
      ),
    ).toBe("SELECT * FROM (\nSELECT a, b FROM t\n) AS q\nORDER BY 2 DESC, 1 ASC");
  });

  test("filters before it sorts", () => {
    const sql = wrapQuery(
      "SELECT * FROM t",
      [{ column: 0, desc: false }],
      [
        { column: "country", op: "=", value: "DE", numeric: false },
        { column: "amount", op: ">", value: "100", numeric: true },
      ],
    );
    expect(sql).toBe(
      'SELECT * FROM (\nSELECT * FROM t\n) AS q\nWHERE "country" = \'DE\'\n  AND "amount" > 100\nORDER BY 1 ASC',
    );
  });
});

describe("filterSql", () => {
  test("quotes names and values so input can't break out", () => {
    expect(filterSql({ column: 'we"ird', op: "=", value: "O'Brien", numeric: false })).toBe(
      `"we""ird" = 'O''Brien'`,
    );
  });

  test("a number column with text compares as text", () => {
    expect(filterSql({ column: "n", op: "=", value: "1; DROP TABLE t", numeric: true })).toBe(
      `"n" = '1; DROP TABLE t'`,
    );
  });

  test("contains, starts with and nulls", () => {
    expect(filterSql({ column: "c", op: "contains", value: "50%", numeric: false })).toBe(
      `contains(lower(CAST("c" AS VARCHAR)), lower('50%'))`,
    );
    expect(filterSql({ column: "c", op: "starts_with", value: "GB", numeric: false })).toBe(
      `starts_with(CAST("c" AS VARCHAR), 'GB')`,
    );
    expect(filterSql({ column: "c", op: "is_null", value: "", numeric: false })).toBe(
      `"c" IS NULL`,
    );
  });
});

describe("errorRange", () => {
  test("finds the token a syntax error quotes", () => {
    const sql = "SELECT * FORM transactions";
    const range = errorRange('Parser Error: syntax error at or near "FORM"', sql);
    expect(range && sql.slice(range.from, range.to)).toBe("FORM");
  });

  test("finds a missing column as a whole word", () => {
    const sql = "SELECT amount_eur, amount FROM t";
    const range = errorRange('Binder Error: Referenced column "amount" not found', sql);
    expect(range && sql.slice(range.from, range.to)).toBe("amount");
    expect(range?.from).toBe(sql.lastIndexOf("amount"));
  });

  test("finds an unquoted table name", () => {
    const sql = "select * from txns";
    const range = errorRange("Catalog Error: Table with name txns does not exist!", sql);
    expect(range && sql.slice(range.from, range.to)).toBe("txns");
  });

  test("gives nothing when the message names nothing in the SQL", () => {
    expect(errorRange("Out of Memory Error: failed to allocate", "SELECT 1")).toBeNull();
  });
});
