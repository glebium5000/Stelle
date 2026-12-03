"""Hypothesis strategies for collection files."""

from hypothesis import strategies as st

from stelle.api.models import (
    ApiKeyAuth,
    BasicAuth,
    BearerAuth,
    BinaryBody,
    DigestAuth,
    FormBody,
    GraphQLBody,
    InheritAuth,
    JsonBody,
    MultipartBody,
    NoAuth,
    NoBody,
    Part,
    RequestDef,
    RequestSettings,
    Row,
    TextBody,
)

# Anything a person or a tool could put in a field: control characters, line breaks of
# every kind, quotes, YAML syntax and text that looks like a number or a boolean.
awkward = st.sampled_from(
    [
        "",
        " ",
        "true",
        "null",
        "~",
        "010",
        "1e3",
        "2026-01-01",
        "- item",
        "key: value",
        "# not a comment",
        "{{name}}",
        "{{secret:key}}",
        "secret:key",
        "'single'",
        '"double"',
        "line one\nline two",
        "line one\nline two\n",
        "trailing space \nnext",
        "\n\nleading blank lines",
        "  indented\n    more\n",
        "tab\there",
        "carriage\r\nreturn",
        "nel\x85here",
        "ls\u2028here",
        "| not a block",
        "> folded?",
        "@at",
        "`tick",
        "%percent",
        "*star",
        "&amp",
        "!bang",
        "[1, 2]",
        "{a: 1}",
        '{\n  "a": {"b": [1, 2, 3]},\n  "c": "{{name}}"\n}',
        "emoji 🚀 and ünïcödé",
    ]
)
text = st.one_of(st.text(max_size=40), awkward)
names = st.one_of(st.text(min_size=1, max_size=20), awkward.filter(bool))
variable_names = st.from_regex(r"[A-Za-z_][A-Za-z0-9_.-]{0,12}", fullmatch=True)

rows = st.builds(Row, name=names, value=text, enabled=st.booleans())
row_lists = st.lists(rows, max_size=4)

auths = st.one_of(
    st.just(InheritAuth(type="inherit")),
    st.just(NoAuth(type="none")),
    st.builds(BearerAuth, type=st.just("bearer"), token=text),
    st.builds(BasicAuth, type=st.just("basic"), username=text, password=text),
    st.builds(
        ApiKeyAuth,
        type=st.just("api_key"),
        key=names,
        value=text,
        add_to=st.sampled_from(["header", "query"]),
    ),
    st.builds(DigestAuth, type=st.just("digest"), username=text, password=text),
)

parts = st.builds(
    Part,
    name=names,
    value=text,
    file=st.none() | names,
    filename=st.none() | names,
    content_type=st.none() | st.just("text/csv"),
    enabled=st.booleans(),
)

bodies = st.one_of(
    st.just(NoBody(type="none")),
    st.builds(JsonBody, type=st.just("json"), content=text),
    st.builds(FormBody, type=st.just("form"), fields=row_lists),
    st.builds(MultipartBody, type=st.just("multipart"), parts=st.lists(parts, max_size=3)),
    st.builds(TextBody, type=st.just("text"), content=text, content_type=names),
    st.builds(BinaryBody, type=st.just("binary"), file=names, content_type=names),
    st.builds(
        GraphQLBody,
        type=st.just("graphql"),
        query=text,
        variables=text,
        operation_name=st.none() | names,
    ),
)

settings = st.builds(
    RequestSettings,
    timeout_seconds=st.none() | st.sampled_from([1.0, 2.5, 30.0, 0.25]),
    follow_redirects=st.none() | st.booleans(),
    max_redirects=st.none() | st.integers(0, 50),
    verify_tls=st.none() | st.booleans(),
    http2=st.none() | st.booleans(),
)

definitions = st.builds(
    RequestDef,
    name=st.none() | names,
    method=st.sampled_from(["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "PURGE"]),
    url=text,
    query=row_lists,
    headers=row_lists,
    body=bodies,
    auth=auths,
    variables=st.dictionaries(variable_names, text, max_size=3),
    settings=settings,
)
