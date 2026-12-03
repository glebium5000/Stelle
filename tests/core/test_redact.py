import pytest
from pydantic import JsonValue

from stelle.core.redact import REDACTED, Redactor, is_secret_key

SECRET_KEYS = [
    "password", "PASSWORD", "db_password", "dbPassword", "passwd", "passphrase",
    "admin_password", "token", "Token", "access_token", "refresh_token", "accessToken",
    "id_token", "HTTPToken", "bearer_token", "secret", "secrets", "client_secret",
    "clientSecret", "Authorization", "authorisation", "proxy-authorization", "api_key",
    "apiKey", "APIKey", "X-Api-Key", "apikey", "terminal_token", "secret_tokens",
    # Plural credential names (STL-05).
    "access_tokens", "refresh_tokens", "id_tokens", "api_keys", "passwords", "secrets",
    "client_secrets", "accessTokens", "oauth_tokens", "bearer-tokens", "session_tokens",
]  # fmt: skip

NOT_SECRET_KEYS = [
    "text", "path", "user", "sql", "url", "host", "max_tokens", "maxTokens", "max-tokens",
    "tokens", "tokens_used", "num_tokens", "prompt_tokens", "completion_tokens",
    "outputTokens", "token_count", "tokenCount", "token_limit", "total_tokens",
    "input_tokens", "cached_tokens", "reasoning_tokens", "tokens_per_second",
    "rate_limit_tokens", "min_tokens", "password_min_length", "max_password_age",
    "secret_count", "api_key_limit", "maximum_token_age", "keys", "key", "passenger",
]  # fmt: skip


@pytest.mark.parametrize("key", SECRET_KEYS)
def test_secret_keys(key: str) -> None:
    assert is_secret_key(key)


@pytest.mark.parametrize("key", NOT_SECRET_KEYS)
def test_ordinary_keys(key: str) -> None:
    assert not is_secret_key(key)


def test_enough_keys_either_way() -> None:
    assert len(SECRET_KEYS) >= 20
    assert len(NOT_SECRET_KEYS) >= 20


def test_counts_keep_their_values() -> None:
    data: JsonValue = {
        "max_tokens": 4096,
        "tokens_used": 12,
        "total_tokens": 99,
        "access_token": "abcd-1234",
        "refresh_tokens": ["rt-12345678"],
    }
    assert Redactor().redact(data) == {
        "max_tokens": 4096,
        "tokens_used": 12,
        "total_tokens": 99,
        "access_token": REDACTED,
        "refresh_tokens": REDACTED,
    }


def test_redacts_values_under_secret_keys() -> None:
    data: JsonValue = {
        "user": "ana",
        "password": "pw-1234",
        "headers": {"Authorization": "Bearer abcdef", "Accept": "json"},
        "items": [{"token": "tok-9999"}],
        "api_key": 123456,
        "secrets": ["a", "b"],
    }
    assert Redactor().redact(data) == {
        "user": "ana",
        "password": REDACTED,
        "headers": {"Authorization": REDACTED, "Accept": "json"},
        "items": [{"token": REDACTED}],
        "api_key": REDACTED,
        "secrets": REDACTED,
    }


def test_keeps_references_booleans_and_nulls() -> None:
    data: JsonValue = {"password": "secret:db", "token": None, "used_secret": True}
    assert Redactor().redact(data) == data


def test_scrubs_keyed_value_from_other_strings() -> None:
    data: JsonValue = {"password": "pw-1234", "summary": "connect with pw-1234 now"}
    assert Redactor().redact(data) == {
        "password": REDACTED,
        "summary": f"connect with {REDACTED} now",
    }


def test_short_values_not_scrubbed_elsewhere() -> None:
    data: JsonValue = {"password": "a", "text": "banana"}
    assert Redactor().redact(data) == {"password": REDACTED, "text": "banana"}


def test_replaces_resolved_values_with_reference() -> None:
    redactor = Redactor(lambda: {"s3cr3t-value": "secret:db"})
    data: JsonValue = {
        "dsn": "postgres://u:s3cr3t-value@host",
        "nested": ["s3cr3t-value"],
        "s3cr3t-value": 1,
    }
    assert redactor.redact(data) == {
        "dsn": "postgres://u:secret:db@host",
        "nested": ["secret:db"],
        "secret:db": 1,
    }
    assert redactor.redact_text("x s3cr3t-value y") == "x secret:db y"


def test_longest_value_replaced_first() -> None:
    redactor = Redactor(lambda: {"abcd": "secret:short", "abcdefgh": "secret:long"})
    assert redactor.redact_text("abcdefgh") == "secret:long"


@pytest.mark.parametrize(
    "value", ["{{token}}", "{{ secret:api_key }}", "{{user}}{{pass}}", " {{$uuid}} "]
)
def test_a_template_is_not_a_secret(value: str) -> None:
    data: JsonValue = {"token": value, "note": f"uses {value}"}
    assert Redactor().redact(data) == data


@pytest.mark.parametrize("value", ["Bearer {{token}}", "abc{{token}}", "{{token", "{{}}"])
def test_text_around_a_template_is_still_hidden(value: str) -> None:
    assert Redactor().redact({"token": value}) == {"token": REDACTED}
