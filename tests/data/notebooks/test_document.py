"""The notebook file format: reading, writing and editing without touching other lines."""

from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stelle.data.notebooks.document import (
    CELL_LANGUAGES,
    Cell,
    Document,
    Prose,
    split_lines,
    valid_cell_id,
)

DEMO = """\
# Revenue

Monthly totals first.

```sql {#monthly_revenue}
select date_trunc('month', ts) as month, sum(amount) as revenue
from transactions group by 1 order by 1
```

Then a chart.

```vega-lite {#revenue_chart data=monthly_revenue}
{"mark": "bar"}
```

```python {#summary}
df = stelle.cell("monthly_revenue")
df.describe()
```
"""


def kinds(doc: Document) -> list[str]:
    return [s.language if isinstance(s, Cell) else "prose" for s in doc.segments]


# Fixed round-trip cases


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(DEMO, id="demo"),
        pytest.param(DEMO.replace("\n", "\r\n"), id="windows line endings"),
        pytest.param(DEMO.replace("\n", "\r"), id="old mac line endings"),
        pytest.param(DEMO.rstrip("\n"), id="no trailing newline"),
        pytest.param("```sql {#a}\nselect 1\n```", id="closing fence ends the file"),
        pytest.param("```sql {#a}\nselect 1", id="fence never closed"),
        pytest.param("```sql", id="only an opening fence"),
        pytest.param("# Notes\n\nJust prose, no cells.\n\n\n", id="prose only"),
        pytest.param("", id="empty file"),
        pytest.param("\n\n\n", id="blank lines only"),
        pytest.param("````markdown\n```sql {#inner}\nselect 1\n```\n````\n", id="nested fences"),
        pytest.param("~~~text\n```sql\nselect 1\n```\n~~~\n", id="backticks inside tildes"),
        pytest.param(
            "```mermaid\ngraph TD; A-->B\n```\n\n```r {#fit}\nlm(y ~ x)\n```\n",
            id="unknown languages",
        ),
        pytest.param(
            '```sql {#a .wide data-x=1 title="Top ten" nonsense}\nselect 1\n```\n',
            id="attributes Stelle doesn't know",
        ),
        pytest.param("```sql   {#a}   \nselect 1\n```   \n", id="odd spacing on the fences"),
        pytest.param("  ```sql {#a}\n  select 1\n\n    indented\n  ```\n", id="indented fence"),
        pytest.param("﻿# Title\n\n```sql\nselect 1\n```\n", id="byte order mark"),
        pytest.param("a\r\nb\nc\rd\n```sql\r\nx\n```\r", id="mixed line endings"),
        pytest.param("Inline ```sql not a fence``` here.\n", id="inline code"),
        pytest.param("    ```sql\n    select 1\n    ```\n", id="indented code block"),
        pytest.param("> ```sql\n> select 1\n> ```\n", id="fence in a quote"),
        pytest.param(
            "```sql\nselect '" + chr(0x2028) + "' -- odd separators \x0b\x0c\n```\n",
            id="separators",
        ),
    ],
)
def test_round_trip(text: str) -> None:
    data = text.encode("utf-8")
    doc = Document.from_bytes(data)
    assert doc.to_bytes() == data
    again = Document.from_bytes(doc.to_bytes())
    assert [s.raw for s in again.segments] == [s.raw for s in doc.segments]


def test_round_trip_on_disk(tmp_path: Path) -> None:
    path = tmp_path / "demo.md"
    data = DEMO.replace("\n", "\r\n").encode("utf-8")
    path.write_bytes(data)
    path.write_bytes(Document.from_bytes(path.read_bytes()).to_bytes())
    assert path.read_bytes() == data


def test_bytes_that_are_not_utf8_survive() -> None:
    data = b"caf\xe9\n\n```sql\nselect '\xff'\n```\n"
    assert Document.from_bytes(data).to_bytes() == data


# What the parser finds


def test_cells_and_prose() -> None:
    doc = Document.parse(DEMO)
    assert kinds(doc) == ["prose", "sql", "prose", "vega-lite", "prose", "python"]
    sql, chart, python = doc.cells
    assert sql.id == "monthly_revenue"
    assert sql.source == (
        "select date_trunc('month', ts) as month, sum(amount) as revenue\n"
        "from transactions group by 1 order by 1"
    )
    assert chart.id == "revenue_chart"
    assert chart.data == "monthly_revenue"
    assert python.source == 'df = stelle.cell("monthly_revenue")\ndf.describe()'
    first = doc.segments[0]
    assert isinstance(first, Prose)
    assert first.text == "# Revenue\n\nMonthly totals first."


def test_nested_fences_are_prose() -> None:
    doc = Document.parse(
        "````markdown\n```sql {#inner}\nselect 1\n```\n````\n\n```sql\nselect 2\n```\n"
    )
    assert kinds(doc) == ["prose", "sql"]
    assert doc.cells[0].source == "select 2"


def test_unknown_languages_are_prose() -> None:
    doc = Document.parse("```mermaid\ngraph TD\n```\n\n```\nplain\n```\n\n```R\nx\n```\n")
    assert kinds(doc) == ["prose"]


def test_language_ignores_case() -> None:
    doc = Document.parse("```SQL {#a}\nselect 1\n```\n")
    assert doc.cells[0].language == "sql"
    assert doc.text.startswith("```SQL")


def test_cell_without_id_or_braces() -> None:
    cell = Document.parse("```python\nprint(1)\n```\n").cells[0]
    assert cell.id is None
    assert cell.attrs == {}


def test_attributes() -> None:
    cell = Document.parse('```sql {.wide #a data=b title="Top ten" flag}\nx\n```\n').cells[0]
    assert cell.id == "a"
    assert cell.attrs == {"data": "b", "title": "Top ten"}


def test_indent_is_stripped_from_source() -> None:
    cell = Document.parse("  ```sql\n  select 1\n\n    , 2\n ```\n").cells[0]
    assert cell.source == "select 1\n\n  , 2"


def test_unclosed_fence_runs_to_the_end() -> None:
    doc = Document.parse("intro\n```sql {#a}\nselect 1\n\nmore")
    assert kinds(doc) == ["prose", "sql"]
    assert doc.cells[0].source == "select 1\n\nmore"
    assert doc.cells[0].closer == ""


@pytest.mark.parametrize(
    ("value", "ok"),
    [("a", True), ("monthly_revenue", True), ("_x9", True), ("9a", False), ("a-b", False)],
)
def test_valid_cell_id(value: str, ok: bool) -> None:
    assert valid_cell_id(value) is ok


def test_newline_is_the_one_most_lines_use() -> None:
    assert Document.parse("a\r\nb\r\nc\n").newline == "\r\n"
    assert Document.parse("a\nb\n").newline == "\n"
    assert Document.parse("no line ending").newline == "\n"


# Edits


def changed_lines(before: str, after: str) -> tuple[int, int, int]:
    """Lines shared at the start and at the end, and how many differ in `before`."""
    old, new = split_lines(before), split_lines(after)
    head = 0
    while head < min(len(old), len(new)) and old[head] == new[head]:
        head += 1
    tail = 0
    while tail < min(len(old), len(new)) - head and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    return head, tail, len(old) - head - tail


def test_editing_a_cell_changes_only_its_lines() -> None:
    doc = Document.parse(DEMO.replace("\n", "\r\n"))
    cell = doc.cells[0]
    edited = doc.set_source(cell.key, "select 1 as month,\n  2 as revenue")
    assert edited.cells[0].source == "select 1 as month,\n  2 as revenue"
    head, _, differ = changed_lines(doc.text, edited.text)
    assert head == 5  # up to and including the opening fence
    assert differ == 2
    assert "\n" not in edited.text.replace("\r\n", "")
    assert edited.cells[0].key == cell.key


def test_same_source_changes_nothing() -> None:
    doc = Document.parse("```sql\nselect 1\r\nfrom t\n```\n")
    assert doc.set_source(doc.cells[0].key, "select 1\nfrom t") is doc


def test_fence_grows_when_the_code_would_close_it() -> None:
    doc = Document.parse("```python {#a}\nprint(1)\n```\nafter\n")
    edited = doc.set_source(doc.cells[0].key, 's = """\n```\n"""')
    assert edited.text == '````python {#a}\ns = """\n```\n"""\n````\nafter\n'
    assert edited.cells[0].source == 's = """\n```\n"""'
    assert kinds(edited) == ["python", "prose"]


def test_editing_an_unclosed_cell_closes_it() -> None:
    doc = Document.parse("```sql {#a}\nselect 1")
    edited = doc.set_source(doc.cells[0].key, "select 2")
    assert edited.text == "```sql {#a}\nselect 2\n```\n"


def test_empty_source() -> None:
    doc = Document.parse("```sql {#a}\nselect 1\n```\n")
    assert doc.set_source(doc.cells[0].key, "").text == "```sql {#a}\n```\n"


def test_set_id_keeps_other_attributes() -> None:
    doc = Document.parse('```sql {.wide #a title="Top ten"}\nselect 1\n```\n')
    key = doc.cells[0].key
    assert doc.set_id(key, "b").text == '```sql {.wide #b title="Top ten"}\nselect 1\n```\n'
    assert doc.set_id(key, None).text == '```sql {.wide title="Top ten"}\nselect 1\n```\n'
    assert doc.set_id(key, "a") is doc


def test_set_id_on_a_cell_without_braces() -> None:
    doc = Document.parse("```sql\r\nselect 1\r\n```\r\n")
    edited = doc.set_id(doc.cells[0].key, "a")
    assert edited.text == "```sql {#a}\r\nselect 1\r\n```\r\n"
    assert edited.set_id(edited.cells[0].key, None).text == doc.text


def test_set_data() -> None:
    doc = Document.parse("```vega-lite {#chart}\n{}\n```\n")
    key = doc.cells[0].key
    with_data = doc.set_data(key, "monthly")
    assert with_data.text == "```vega-lite {#chart data=monthly}\n{}\n```\n"
    assert with_data.set_data(key, "other").cells[0].data == "other"
    assert with_data.set_data(key, None).text == doc.text


def test_edit_prose_keeps_the_blank_lines_around_it() -> None:
    doc = Document.parse("```sql\nx\n```\n\nOld words.\n\n```sql\ny\n```\n")
    prose = doc.segments[1]
    edited = doc.set_prose(prose.key, "New words.\nTwo lines.")
    assert edited.text == "```sql\nx\n```\n\nNew words.\nTwo lines.\n\n```sql\ny\n```\n"
    assert edited.segments[1].key == prose.key


def test_emptying_prose_leaves_one_blank_line() -> None:
    doc = Document.parse("```sql\nx\n```\n\nWords.\n\n```sql\ny\n```\n")
    assert doc.set_prose(doc.segments[1].key, "  ").text == "```sql\nx\n```\n\n```sql\ny\n```\n"


def test_a_fence_typed_into_prose_becomes_a_cell() -> None:
    doc = Document.parse("Intro.\n")
    edited = doc.set_prose(doc.segments[0].key, "Intro.\n\n```sql {#a}\nselect 1\n```")
    assert kinds(edited) == ["prose", "sql"]


def test_insert_cell_at_the_end() -> None:
    doc = Document.parse("# Title\n")
    edited = doc.insert_cell(len(doc.segments), language="sql", source="select 1", cell_id="a")
    assert edited.text == "# Title\n\n```sql {#a}\nselect 1\n```\n"


def test_insert_cell_into_a_file_without_a_final_newline() -> None:
    doc = Document.parse("# Title\r\n\r\nlast line")
    edited = doc.insert_cell(len(doc.segments), language="python", source="1 + 1")
    assert edited.text == "# Title\r\n\r\nlast line\r\n\r\n```python\r\n1 + 1\r\n```\r\n"


def test_insert_cell_between_cells() -> None:
    doc = Document.parse("```sql {#a}\nx\n```\n\n```sql {#c}\nz\n```\n")
    after_a = doc.index_of(doc.cells[0].key) + 1
    edited = doc.insert_cell(after_a, language="sql", source="y", cell_id="b")
    assert edited.text == "```sql {#a}\nx\n```\n\n```sql {#b}\ny\n```\n\n```sql {#c}\nz\n```\n"
    assert [c.id for c in edited.cells] == ["a", "b", "c"]
    # The cells that were there keep their keys.
    assert edited.cells[0].key == doc.cells[0].key
    assert edited.cells[2].key == doc.cells[1].key


def test_insert_cell_at_the_start() -> None:
    doc = Document.parse("# Title\n")
    assert doc.insert_cell(0, language="sql", source="x").text == "```sql\nx\n```\n\n# Title\n"


def test_insert_into_an_empty_file() -> None:
    doc = Document.parse("")
    assert (
        doc.insert_cell(0, language="sql", source="x", cell_id="a").text == "```sql {#a}\nx\n```\n"
    )


def test_insert_chart_with_data() -> None:
    doc = Document.parse("")
    edited = doc.insert_cell(0, language="vega-lite", source="{}", cell_id="c", data="a")
    assert edited.text == "```vega-lite {#c data=a}\n{}\n```\n"


def test_insert_prose() -> None:
    doc = Document.parse("```sql\nx\n```\n")
    edited = doc.insert_prose(len(doc.segments), "\nSome words.\n\n")
    assert edited.text == "```sql\nx\n```\n\nSome words.\n"
    assert doc.insert_prose(0, "   ") is doc


def test_delete_cell() -> None:
    doc = Document.parse("a\n\n```sql {#x}\n1\n```\n\nb\n\n```sql {#y}\n2\n```\n")
    assert doc.delete(doc.cells[0].key).text == "a\n\nb\n\n```sql {#y}\n2\n```\n"
    assert doc.delete(doc.cells[1].key).text == "a\n\n```sql {#x}\n1\n```\n\nb\n"


def test_insert_then_delete_gives_the_file_back() -> None:
    doc = Document.parse("# Title\n\n```sql {#a}\nx\n```\n")
    added = doc.insert_cell(len(doc.segments), language="sql", source="y", cell_id="b")
    assert added.delete(added.cells[-1].key).text == doc.text


def test_unused_id() -> None:
    doc = Document.parse("```sql {#cell_1}\nx\n```\n```sql {#CELL_2}\ny\n```\n")
    assert doc.unused_id() == "cell_3"


def test_cell_by_id_ignores_case() -> None:
    doc = Document.parse("```sql {#Monthly}\nx\n```\n")
    found = doc.cell_by_id("monthly")
    assert found is not None
    assert found.id == "Monthly"
    assert doc.cell_by_id("other") is None


# Property tests

Case = tuple[str, list[tuple[str, str | None, str]]]

ENDINGS = st.sampled_from(["\n", "\r\n", "\r"])
WORDS = st.text(
    alphabet=st.sampled_from(list("abcxyz019 _-.,;:()[]{}#=*'\"`~<>|/\\éß✓\t")), max_size=30
)
IDS = st.from_regex(r"[a-z_][a-z0-9_]{0,10}", fullmatch=True)


def _not_a_fence(line: str) -> bool:
    stripped = line.lstrip(" ")
    indent = len(line) - len(stripped)
    return indent > 3 or not stripped.startswith(("```", "~~~"))


PROSE_LINES = WORDS.filter(_not_a_fence)


@st.composite
def cell_blocks(draw: st.DrawFn) -> tuple[str, str, str | None, str]:
    """A cell as text, with the language, id and source the parser should find."""
    ending = draw(ENDINGS)
    char = draw(st.sampled_from("`~"))
    fence = char * draw(st.integers(3, 5))
    indent = " " * draw(st.integers(0, 3))
    language = draw(st.sampled_from(CELL_LANGUAGES))
    written = draw(st.sampled_from([language, language.upper()]))
    cell_id = draw(st.none() | IDS)
    extras = draw(
        st.lists(st.sampled_from([".wide", "data=other", 'title="a b"', "flag"]), max_size=2)
    )
    tokens = ([f"#{cell_id}"] if cell_id else []) + extras
    info = written + (" {" + " ".join(tokens) + "}" if tokens else "")
    lines = draw(st.lists(WORDS.filter(lambda s: char * 3 not in s), max_size=4))
    raw = indent + fence + info + ending
    raw += "".join(indent + line + ending for line in lines)
    raw += indent + fence + ending
    return raw, language, cell_id, "\n".join(lines)


@st.composite
def other_blocks(draw: st.DrawFn) -> str:
    """A fenced block in a language Stelle doesn't run, which may hold a cell-like fence."""
    ending = draw(ENDINGS)
    language = draw(st.sampled_from(["", "json", "text", "mermaid", "r", "sqlite"]))
    inner = draw(st.sampled_from(["", "```sql {#inner}", "~~~python", "```"]))
    body = draw(st.lists(st.sampled_from(["x", "", "  y", inner]), max_size=3))
    fence = "`````"
    return fence + language + ending + "".join(line + ending for line in body) + fence + ending


@st.composite
def prose_blocks(draw: st.DrawFn) -> str:
    ending = draw(ENDINGS)
    lines = draw(st.lists(PROSE_LINES, min_size=1, max_size=4))
    return "".join(line + ending for line in lines)


@st.composite
def notebooks(draw: st.DrawFn) -> Case:
    """A notebook as text and the cells in it, in order."""
    parts: list[str] = []
    expected: list[tuple[str, str | None, str]] = []
    blocks = draw(st.lists(st.one_of(cell_blocks(), other_blocks(), prose_blocks()), max_size=8))
    for block in blocks:
        if isinstance(block, tuple):
            raw, language, cell_id, source = block
            parts.append(raw)
            expected.append((language, cell_id, source))
        else:
            parts.append(block)
    text = "".join(parts)
    if draw(st.booleans()) and text.endswith(("\n", "\r")):
        # A file without a final newline: the last line loses its ending, nothing else.
        text = text[:-2] if text.endswith("\r\n") else text[:-1]
    return text, expected


FUZZ = st.text(
    alphabet=st.sampled_from(list("`~ \n\r\t{}#=.sqlpythonvega-lite﻿aé\"'")), max_size=120
)


@settings(deadline=None, max_examples=300)
@given(st.binary(max_size=300))
def test_any_bytes_round_trip(data: bytes) -> None:
    assert Document.from_bytes(data).to_bytes() == data


@settings(deadline=None, max_examples=300)
@given(FUZZ)
def test_fuzzed_text_round_trips_and_parses_the_same_twice(text: str) -> None:
    doc = Document.parse(text)
    assert doc.to_bytes() == text.encode("utf-8")
    again = Document.from_bytes(doc.to_bytes())
    assert [(type(s), s.raw) for s in again.segments] == [(type(s), s.raw) for s in doc.segments]
    assert len({s.key for s in doc.segments}) == len(doc.segments)


@settings(deadline=None, max_examples=300)
@given(notebooks())
def test_generated_notebooks_round_trip(
    case: Case,
) -> None:
    text, expected = case
    doc = Document.from_bytes(text.encode("utf-8"))
    assert doc.to_bytes() == text.encode("utf-8")
    found = [(c.language, c.id, c.source) for c in doc.cells]
    assert found == expected


@settings(deadline=None, max_examples=300)
@given(notebooks(), st.data(), st.lists(WORDS, max_size=4))
def test_editing_one_cell_leaves_every_other_line_alone(
    case: Case, data: st.DataObject, lines: list[str]
) -> None:
    text, _ = case
    doc = Document.parse(text)
    if not doc.cells:
        return
    cell = data.draw(st.sampled_from(doc.cells))
    index = doc.index_of(cell.key)
    source = "\n".join(lines)
    edited = doc.set_source(cell.key, source)

    assert len(edited.segments) == len(doc.segments)
    for position, (old, new) in enumerate(zip(doc.segments, edited.segments, strict=True)):
        if position != index:
            assert new.raw == old.raw
            assert new.key == old.key
    changed = edited.segments[index]
    assert isinstance(changed, Cell)
    assert changed.source == source
    assert (changed.language, changed.id, changed.attrs) == (cell.language, cell.id, cell.attrs)
    # Reading the edited file back finds the same cells.
    again = Document.parse(edited.text)
    assert [s.raw for s in again.segments] == [s.raw for s in edited.segments]


@settings(deadline=None, max_examples=200)
@given(notebooks(), st.data(), st.none() | IDS)
def test_changing_an_id_changes_one_line(
    case: Case, data: st.DataObject, new_id: str | None
) -> None:
    text, _ = case
    doc = Document.parse(text)
    if not doc.cells:
        return
    cell = data.draw(st.sampled_from(doc.cells))
    edited = doc.set_id(cell.key, new_id)
    changed = edited.cell(cell.key)
    assert changed.id == new_id
    assert changed.body == cell.body
    assert changed.closer == cell.closer
    assert changed.source == cell.source
    _, _, differ = changed_lines(doc.text, edited.text)
    assert differ <= 1


@settings(deadline=None, max_examples=200)
@given(FUZZ, st.data(), FUZZ)
def test_fuzzed_edits_stay_inside_the_cell(text: str, data: st.DataObject, source: str) -> None:
    doc = Document.parse(text)
    if not doc.cells:
        return
    cell = data.draw(st.sampled_from(doc.cells))
    index = doc.index_of(cell.key)
    edited = doc.set_source(cell.key, source)
    assert [s.raw for s in edited.segments[:index]] == [s.raw for s in doc.segments[:index]]
    assert [s.raw for s in edited.segments[index + 1 :]] == [
        s.raw for s in doc.segments[index + 1 :]
    ]
    normal = source.replace("\r\n", "\n").replace("\r", "\n")
    assert edited.cell(cell.key).source == normal


@settings(deadline=None, max_examples=200)
@given(notebooks(), st.data())
def test_inserting_a_cell_keeps_every_line_that_was_there(case: Case, data: st.DataObject) -> None:
    text, expected = case
    doc = Document.parse(text)
    index = data.draw(st.integers(0, len(doc.segments)))
    edited = doc.insert_cell(index, language="sql", source="select 1", cell_id="brand_new")
    assert len(edited.cells) == len(expected) + 1
    added = edited.cell_by_id("brand_new")
    assert added is not None
    assert added.source == "select 1"
    old_lines = [line.rstrip("\r\n") for line in split_lines(doc.text)]
    remaining = iter(line.rstrip("\r\n") for line in split_lines(edited.text))
    assert all(line in remaining for line in old_lines)


def test_inserting_before_a_bare_line_feed_in_a_cr_file_keeps_it() -> None:
    # Found by Hypothesis: the new cell's last CR and the next line's LF read as one CRLF.
    doc = Document.parse("\n`````\r`````\r")
    edited = doc.insert_cell(0, language="sql", source="select 1", cell_id="brand_new")
    assert edited.text == "```sql {#brand_new}\rselect 1\r```\r\n\n`````\r`````\r"
    assert edited.text.endswith(doc.text)
