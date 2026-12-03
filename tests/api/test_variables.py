"""Variable resolution: levels, dynamic values, secret references and what's missing."""

import re

import pytest

from stelle.api.engine import ApiEngine
from stelle.api.models import (
    BasicAuth,
    BearerAuth,
    JsonBody,
    RequestDef,
    Row,
)
from stelle.api.variables import Layer, Resolved, Scope, SecretPart, references
from stelle.core.errors import StelleError
from tests.api.conftest import UI, Write


def scope(**layers: dict[str, str]) -> Scope:
    return Scope([Layer(name, variables) for name, variables in layers.items()])


def test_later_levels_win() -> None:
    s = scope(
        collection={"host": "c.example", "only_c": "1", "x": "c"},
        environment={"host": "e.example", "x": "e"},
        request={"x": "r"},
    )
    assert s.resolve("{{host}}/{{only_c}}/{{x}}", "the URL").masked() == "e.example/1/r"


def test_variables_can_use_variables() -> None:
    s = scope(collection={"base": "https://{{host}}", "host": "{{sub}}.example.com", "sub": "api"})
    assert s.resolve("{{base}}/v1", "the URL").masked() == "https://api.example.com/v1"


def test_whitespace_inside_the_braces_is_fine_and_other_braces_are_text() -> None:
    s = scope(request={"a": "1"})
    assert s.resolve("{{ a }}{{a}}", "x").masked() == "11"
    for literal in ("{a}", "{{}}", "{{a b}}", "{{ a", "{ {a} }", '{"k": {"n": 1}}'):
        assert s.resolve(literal, "x").masked() == literal


def test_a_missing_variable_names_itself_and_the_field() -> None:
    s = scope(collection={}, environment={})
    with pytest.raises(StelleError) as caught:
        s.resolve("Bearer {{tokn}}", "the header Authorization")
    assert caught.value.code == "variable_not_found"
    message = caught.value.message
    assert "{{tokn}}" in message
    assert "the header Authorization" in message
    assert "collection, environment" in message


def test_a_missing_variable_inside_a_variable_says_which_one() -> None:
    s = scope(collection={"base": "https://{{host}}"})
    with pytest.raises(StelleError) as caught:
        s.resolve("{{base}}/x", "the URL")
    assert "{{host}}" in caught.value.message
    assert "the variable base from collection" in caught.value.message


def test_a_cycle_is_reported_not_followed() -> None:
    s = scope(collection={"a": "{{b}}", "b": "{{a}}"})
    with pytest.raises(StelleError) as caught:
        s.resolve("{{a}}", "the URL")
    assert caught.value.code == "variable_cycle"
    assert "a -> b -> a" in caught.value.message


def test_dynamic_values() -> None:
    s = scope()
    uuid = s.resolve("{{$uuid}}", "x").masked()
    assert re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", uuid
    )
    assert s.resolve("{{$uuid}}", "x").masked() != uuid
    assert re.fullmatch(r"\d{10}", s.resolve("{{$timestamp}}", "x").masked())
    iso = s.resolve("{{$isoTimestamp}}", "x").masked()
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", iso)
    assert 0 <= int(s.resolve("{{$randomInt}}", "x").masked()) <= 1000
    with pytest.raises(StelleError) as caught:
        s.resolve("{{$guid}}", "the body")
    assert caught.value.code == "variable_not_found"
    assert "$uuid" in caught.value.message


def test_a_variable_named_like_a_dynamic_value_does_not_shadow_it() -> None:
    s = scope(request={"uuid": "mine"})
    assert s.resolve("{{uuid}}", "x").masked() == "mine"
    assert s.resolve("{{$uuid}}", "x").masked() != "mine"


def test_secrets_stay_names_until_revealed() -> None:
    s = scope(environment={"key": "{{secret:api_key}}", "plain": "secret:db_pass"})
    resolved = s.resolve("k={{key}}&p={{plain}}&d={{secret:db_pass}}", "the URL")
    assert resolved.secrets == {"api_key", "db_pass"}
    assert resolved.masked() == "k=secret:api_key&p=secret:db_pass&d=secret:db_pass"
    values = {"api_key": "A B", "db_pass": "p&w"}
    assert resolved.reveal(values) == "k=A B&p=p&w&d=p&w"
    assert resolved.reveal(values, lambda v: v.replace(" ", "+")) == "k=A+B&p=p&w&d=p&w"


def test_a_whole_value_reference_is_a_secret_but_a_partial_one_is_text() -> None:
    s = scope()
    assert s.resolve("secret:api_key", "x") == Resolved((SecretPart("api_key"),))
    assert s.resolve("Bearer secret:api_key", "x").secrets == frozenset()
    assert references("secret:api_key") == {"api_key"}
    assert references("a {{secret:one}} b {{ secret:two }}") == {"one", "two"}
    assert references("{{one}} secret:two") == frozenset()


def test_every_field_of_a_request_is_filled_in(engine: ApiEngine, write: Write) -> None:
    write(
        "v/collection.yaml",
        """
        name: V
        base_url: https://{{host}}/api/
        variables:
          host: collection.example
          level: collection
          from_collection: c
        """,
    )
    write(
        "v/environments/prod.yaml",
        "variables:\n  host: prod.example\n  level: environment\n  from_env: e\n",
    )
    request = RequestDef(
        url="/{{level}}/items",
        query=[Row(name="{{from_env}}", value="{{from_collection}}")],
        headers=[Row(name="X-{{level}}", value="v-{{from_env}}")],
        body=JsonBody(type="json", content='{"level": "{{level}}"}'),
        auth=BasicAuth(type="basic", username="{{from_env}}", password="{{secret:db_pass}}"),
        variables={"level": "request"},
    )
    plan = engine.plan_adhoc(request, "v", "prod")
    assert plan.url.masked() == "https://prod.example/api/request/items"
    assert [(p.name.masked(), p.value.masked()) for p in plan.query] == [("e", "c")]
    assert [(p.name.masked(), p.value.masked()) for p in plan.headers] == [("X-request", "v-e")]
    assert plan.content is not None and plan.content.masked() == '{"level": "request"}'
    assert plan.auth.first.masked() == "e"
    assert plan.auth.second.masked() == "secret:db_pass"
    assert plan.secrets == {"db_pass"}

    without_env = engine.plan_adhoc(RequestDef(url="/{{level}}"), "v", None)
    assert without_env.url.masked() == "https://collection.example/api/collection"


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"url": "https://{{nope}}/x"}, "the URL"),
        ({"query": [Row(name="q", value="{{nope}}")]}, "the query parameter q"),
        ({"headers": [Row(name="X-A", value="{{nope}}")]}, "the header X-A"),
        ({"body": JsonBody(type="json", content="{{nope}}")}, "the body"),
        ({"auth": BearerAuth(type="bearer", token="{{nope}}")}, "the bearer token"),
    ],
)
def test_an_unresolved_variable_stops_the_send_and_names_the_field(
    engine: ApiEngine, change: dict[str, object], field: str
) -> None:
    request = RequestDef(url="https://example.com").model_copy(update=change)
    with pytest.raises(StelleError) as caught:
        engine.start_adhoc(request, None, None, UI)
    assert caught.value.code == "variable_not_found"
    assert "{{nope}}" in caught.value.message
    assert field in caught.value.message
    assert engine.history.search()[0] == 0


def test_a_disabled_row_is_not_resolved(engine: ApiEngine) -> None:
    request = RequestDef(
        url="https://example.com",
        headers=[Row(name="X-Off", value="{{nope}}", enabled=False)],
    )
    assert engine.plan_adhoc(request, None, None).headers == []


def test_a_relative_url_needs_a_base_url(engine: ApiEngine) -> None:
    with pytest.raises(StelleError) as caught:
        engine.plan_adhoc(RequestDef(url="/x"), None, None)
    assert caught.value.code == "variable_not_found"
    assert "base URL" in caught.value.message
