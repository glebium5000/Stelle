"""Dependencies between cells, running order, cycles and other problems found by reading."""

from stelle.data.notebooks.document import Document
from stelle.data.notebooks.graph import Graph, TableName, python_reads, sql_tables


def cell(language: str, source: str, cell_id: str | None = None, data: str | None = None) -> str:
    attrs = ([f"#{cell_id}"] if cell_id else []) + ([f"data={data}"] if data else [])
    info = language + (" {" + " ".join(attrs) + "}" if attrs else "")
    return f"```{info}\n{source}\n```\n\n"


def graph(*cells: str, known: set[str] | None = None, schema: str | None = "nb_demo") -> Graph:
    return Graph(Document.parse("".join(cells)), schema=schema, known_tables=known)


def reads(g: Graph, cell_id: str) -> list[str | None]:
    node = g.node_by_id(cell_id)
    assert node is not None
    return [g.by_key[k].id for k in node.reads]


def problem(g: Graph, cell_id: str) -> str | None:
    node = g.node_by_id(cell_id)
    assert node is not None
    return node.problem.code if node.problem else None


def order(g: Graph) -> list[str]:
    return [g.by_key[k].label for k in g.order]


# What a statement reads


def test_sql_tables() -> None:
    assert sql_tables("select * from a join b.c on true, d.e.f") == [
        TableName("a"),
        TableName("c", "b"),
        TableName("f", "e", "d"),
    ]


def test_sql_tables_leave_out_ctes() -> None:
    sql = "with a as (select * from base), b as (select * from a) select * from b join other on 1=1"
    assert sql_tables(sql) == [TableName("base"), TableName("other")]


def test_sql_tables_in_subqueries_and_set_operations() -> None:
    sql = (
        "select (select max(x) from s1) from t1 where y in (select y from s2) "
        "union select 1 from t2"
    )
    assert {t.name for t in sql_tables(sql)} == {"s1", "t1", "s2", "t2"}


def test_sql_tables_skip_functions_and_files() -> None:
    assert sql_tables("select * from range(10), read_parquet('x.parquet')") == []


def test_a_file_path_is_not_an_unknown_cell() -> None:
    g = graph(cell("sql", "select * from 'data/y.csv'", "from_file"), known=set())
    assert problem(g, "from_file") is None


def test_sql_tables_of_describe_and_summarize() -> None:
    assert sql_tables("describe monthly") == [TableName("monthly")]
    assert sql_tables("summarize select * from monthly") == [TableName("monthly")]


def test_sql_that_does_not_parse_reads_nothing() -> None:
    assert sql_tables("select from where (") == []
    assert sql_tables("") == []


def test_python_reads() -> None:
    source = (
        'a = stelle.cell("monthly")\n'
        "b = stelle.sql('select * from top where n > 1')\n"
        "c = stelle.cell(name)\n"
        'd = other.cell("x")\n'
    )
    assert python_reads(source) == (["monthly"], ["select * from top where n > 1"])
    assert python_reads("def broken(:") == ([], [])


# Reads between cells


def test_sql_cells_read_each_other_by_id() -> None:
    g = graph(
        cell("sql", "select * from transactions", "base"),
        cell("sql", "select count(*) from base", "counted"),
        cell("sql", "select * from BASE b join nb_demo.counted c on true", "both"),
        cell("sql", "select * from main.base", "explicit_main"),
    )
    assert reads(g, "base") == []
    assert reads(g, "counted") == ["base"]
    assert reads(g, "both") == ["base", "counted"]
    assert reads(g, "explicit_main") == []
    base = g.node_by_id("base")
    assert base is not None
    assert [g.by_key[k].id for k in base.read_by] == ["counted", "both"]


def test_a_cte_with_a_cells_name_is_not_a_read() -> None:
    g = graph(
        cell("sql", "select 1 as x", "base"),
        cell("sql", "with base as (select 2 as x) select * from base", "shadow"),
    )
    assert reads(g, "shadow") == []


def test_python_and_chart_reads() -> None:
    g = graph(
        cell("sql", "select 1 as x", "base"),
        cell("python", 'df = stelle.cell("base")\nstelle.sql("select * from base")', "py"),
        cell("python", 'stelle.cell("py")', "py2"),
        cell("vega-lite", '{"mark": "bar"}', "chart", data="base"),
        cell("vega-lite", '{"mark": "bar"}', "chart2", data="py"),
    )
    assert reads(g, "py") == ["base"]
    assert reads(g, "py2") == ["py"]
    assert reads(g, "chart") == ["base"]
    assert reads(g, "chart2") == ["py"]
    assert all(n.problem is None for n in g.nodes)


def test_order_follows_reads_then_the_document() -> None:
    g = graph(
        cell("sql", "select * from second", "first"),
        cell("sql", "select 1", "second"),
        cell("sql", "select 2", "third"),
        cell("python", 'stelle.cell("first")', "fourth"),
    )
    assert order(g) == ["second", "first", "third", "fourth"]


def test_upstream_and_downstream() -> None:
    g = graph(
        cell("sql", "select 1 as x", "a"),
        cell("sql", "select * from a", "b"),
        cell("sql", "select * from b", "c"),
        cell("sql", "select 2", "d"),
        cell("python", 'stelle.cell("b")', "p"),
    )
    a, c = g.node_by_id("a"), g.node_by_id("c")
    assert a is not None and c is not None
    assert [g.by_key[k].id for k in g.downstream([a.key])] == ["b", "c", "p"]
    assert [g.by_key[k].id for k in g.upstream([c.key])] == ["a", "b"]


# Problems


def test_cycle_between_two_cells_is_reported_on_both() -> None:
    g = graph(
        cell("sql", "select * from b", "a"),
        cell("sql", "select * from a", "b"),
        cell("sql", "select 1", "fine"),
        cell("sql", "select * from a", "reader"),
    )
    assert problem(g, "a") == "cell_cycle"
    assert problem(g, "b") == "cell_cycle"
    node = g.node_by_id("a")
    assert node is not None and node.problem is not None
    assert "`a` and `b` read from each other" in node.problem.message
    assert problem(g, "fine") is None
    assert problem(g, "reader") == "blocked"
    assert order(g) == ["fine", "reader"]
    assert node.content_key is None


def test_longer_cycle_and_self_reference() -> None:
    g = graph(
        cell("sql", "select * from c", "a"),
        cell("sql", "select * from a", "b"),
        cell("sql", "select * from b", "c"),
        cell("sql", "select * from me", "me"),
    )
    node = g.node_by_id("b")
    assert node is not None and node.problem is not None
    assert "`a`, `b` and `c` read from each other in a loop" in node.problem.message
    me = g.node_by_id("me")
    assert me is not None and me.problem is not None
    assert "reads from itself" in me.problem.message


def test_unknown_names() -> None:
    g = graph(
        cell("sql", "select * from transactions", "ok"),
        cell("sql", "select * from nowhere", "bad"),
        cell("sql", "select * from crm.public.users", "qualified"),
        cell("python", 'stelle.cell("missing")', "py"),
        cell("vega-lite", "{}", "chart", data="missing"),
        known={"transactions"},
    )
    assert problem(g, "ok") is None
    assert problem(g, "bad") == "unknown_cell"
    assert problem(g, "qualified") is None
    assert problem(g, "py") == "unknown_cell"
    assert problem(g, "chart") == "unknown_cell"


def test_unknown_tables_are_left_to_duckdb_without_a_catalog() -> None:
    g = graph(cell("sql", "select * from nowhere", "bad"), known=None)
    assert problem(g, "bad") is None


def test_sql_cannot_read_python_or_charts() -> None:
    g = graph(
        cell("python", "1", "py"),
        cell("sql", "select * from py", "reader"),
        cell("vega-lite", "{}", "chart"),
        cell("python", 'stelle.cell("chart")', "py2"),
    )
    assert problem(g, "reader") == "wrong_cell_kind"
    assert problem(g, "py2") == "wrong_cell_kind"


def test_duplicate_and_invalid_ids() -> None:
    g = Graph(
        Document.parse(
            cell("sql", "select 1", "twin")
            + cell("sql", "select 2", "Twin")
            + cell("sql", "select 3", "not-a-name")
            + cell("sql", "select * from twin", "reader")
        )
    )
    assert [n.problem.code if n.problem else None for n in g.nodes] == [
        "duplicate_cell_id",
        "duplicate_cell_id",
        "invalid_cell_id",
        "blocked",
    ]


def test_chart_spec_has_to_be_a_json_object() -> None:
    g = graph(
        cell("sql", "select 1 as x", "base"),
        cell("vega-lite", '{"mark": ', "broken", data="base"),
        cell("vega-lite", "[1, 2]", "list", data="base"),
        cell("vega-lite", "", "empty", data="base"),
    )
    assert problem(g, "broken") == "invalid_chart"
    assert problem(g, "list") == "invalid_chart"
    assert problem(g, "empty") is None


# Content keys


def keys(g: Graph) -> dict[str, str | None]:
    return {n.label: n.content_key for n in g.nodes}


def test_content_key_changes_with_the_source_and_with_what_it_reads() -> None:
    before = keys(
        graph(
            cell("sql", "select 1 as x", "a"),
            cell("sql", "select * from a", "b"),
            cell("sql", "select 2", "c"),
        )
    )
    after = keys(
        graph(
            cell("sql", "select 10 as x", "a"),
            cell("sql", "select * from a", "b"),
            cell("sql", "select 2", "c"),
        )
    )
    assert before["a"] != after["a"]
    assert before["b"] != after["b"]
    assert before["c"] == after["c"]


def test_content_key_ignores_prose_and_position() -> None:
    plain = keys(graph(cell("sql", "select 1", "a")))
    moved = keys(Graph(Document.parse("# Title\n\nWords.\n\n" + cell("sql", "select 1", "a"))))
    assert plain == moved
