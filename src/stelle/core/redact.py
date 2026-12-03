"""Scrub secrets out of anything the core writes to disk.

Two rules, applied together:

1. Any value that came from `Secrets.resolve()` is replaced by `secret:<name>`.
2. Any value under a key that looks like a secret (`password`, `token`, `secret`,
   `authorization`, `api_key` and so on, any case) is replaced by `[redacted]`,
   unless it is a `secret:<name>` reference, a boolean or null, or nothing but
   `{{...}}` templates, such as `{{token}}` or `{{secret:name}}`. A template names
   where a value comes from and holds none. The replaced value is also scrubbed
   from every other string in the same record, such as a summary that quotes it.

Counts aren't secrets: a key with the word `count`, `limit`, `max` or `min` in it,
such as `max_tokens` or `token_count`, doesn't match. The word `tokens` means a count
of model tokens (`tokens_used`, `prompt_tokens`) unless the word before it names a
kind of credential, as in `access_tokens` or `refresh_tokens`.
"""

import re
from collections.abc import Callable, Mapping

from pydantic import JsonValue

REDACTED = "[redacted]"
SECRET_REF_PREFIX = "secret:"

SECRET_KEY = re.compile(
    r"pass(word|wd|phrase)|token|secret|authori[sz]ation|api_?key", re.IGNORECASE
)
"""Keys whose values are treated as secrets, matched against the key's words joined by `_`."""

NOT_SECRET_WORDS = frozenset(
    {"count", "counts", "limit", "limits", "max", "maximum", "min", "minimum"}
)
"""A key with one of these words holds a number about secrets, not a secret."""

PLURAL_TOKENS = "tokens"
"""`tokens` usually means a count of model tokens, as in `tokens_used`, and is ignored."""

CREDENTIAL_TOKEN_KINDS = frozenset(
    {
        "access", "api", "app", "auth", "bearer", "client", "csrf", "id", "jwt", "oauth",
        "personal", "refresh", "session", "xsrf",
    }
)  # fmt: skip
"""Words that make the next word `tokens` mean credentials: `access_tokens`, `id_tokens`."""

_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")

MIN_SCRUB_LENGTH = 4
"""Shorter values are still redacted under their key but not searched for in other strings.

Searching for a one-letter password would mangle every string that contains that letter.
"""


def key_words(key: str) -> list[str]:
    """Split a key into lower-case words: `maxTokens` and `max-tokens` both give max, tokens."""
    return [w.lower() for w in _WORD.findall(key)]


def is_secret_key(key: str) -> bool:
    words = key_words(key)
    if any(w in NOT_SECRET_WORDS for w in words):
        return False
    kept: list[str] = []
    for i, word in enumerate(words):
        if word != PLURAL_TOKENS:
            kept.append(word)
        elif i > 0 and words[i - 1] in CREDENTIAL_TOKEN_KINDS:
            kept.append("token")
    return SECRET_KEY.search("_".join(kept)) is not None


def is_secret_ref(value: object) -> bool:
    return isinstance(value, str) and value.startswith(SECRET_REF_PREFIX)


TEMPLATES_ONLY = re.compile(r"^\s*(?:\{\{[^{}]{1,200}\}\}\s*)+\Z")


def is_template(value: object) -> bool:
    """A value that is only `{{...}}` templates: `{{token}}`, `{{secret:name}}`."""
    return isinstance(value, str) and TEMPLATES_ONLY.match(value) is not None


class Redactor:
    """Replaces secret values in JSON-like data.

    `known` returns the values resolved so far in this process, mapped to
    their `secret:<name>` reference.
    """

    def __init__(self, known: Callable[[], Mapping[str, str]] | None = None) -> None:
        self._known: Callable[[], Mapping[str, str]] = known or _nothing_known

    def redact(self, value: JsonValue, context: JsonValue = None) -> JsonValue:
        """Redact `value`. Secrets found under secret-like keys in `context` are
        scrubbed from it too, so pass the call's arguments when redacting its
        result, summary or error."""
        replacements: dict[str, str] = {}
        _collect_keyed_secrets(context, replacements)
        _collect_keyed_secrets(value, replacements)
        replacements.update(self._known())
        ordered = sorted(
            ((v, r) for v, r in replacements.items() if len(v) >= MIN_SCRUB_LENGTH),
            key=lambda item: len(item[0]),
            reverse=True,
        )
        return _scrub(value, ordered)

    def redact_text(self, text: str, context: JsonValue = None) -> str:
        result = self.redact(text, context)
        assert isinstance(result, str)
        return result


def _nothing_known() -> Mapping[str, str]:
    return {}


def _collect_keyed_secrets(value: JsonValue, found: dict[str, str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if (
                is_secret_key(key)
                and isinstance(item, str)
                and not is_secret_ref(item)
                and not is_template(item)
            ):
                found[item] = REDACTED
            _collect_keyed_secrets(item, found)
    elif isinstance(value, list):
        for item in value:
            _collect_keyed_secrets(item, found)


def _scrub(value: JsonValue, replacements: list[tuple[str, str]]) -> JsonValue:
    if isinstance(value, str):
        for secret, replacement in replacements:
            if secret in value:
                value = value.replace(secret, replacement)
        return value
    if isinstance(value, dict):
        out: dict[str, JsonValue] = {}
        for key, item in value.items():
            clean_key = _scrub(key, replacements)
            assert isinstance(clean_key, str)
            if is_secret_key(key) and _can_hold_secret(item):
                out[clean_key] = REDACTED
            else:
                out[clean_key] = _scrub(item, replacements)
        return out
    if isinstance(value, list):
        return [_scrub(item, replacements) for item in value]
    return value


def _can_hold_secret(value: JsonValue) -> bool:
    """True or false and null can't carry a secret, and a reference or a template is safe
    to keep."""
    return not (
        value is None or isinstance(value, bool) or is_secret_ref(value) or is_template(value)
    )


def truncate(value: JsonValue, max_chars: int = 1000, max_items: int = 100) -> JsonValue:
    """Shorten long strings and lists so audit entries stay small."""
    if isinstance(value, str):
        if len(value) > max_chars:
            return value[:max_chars] + f"... [{len(value) - max_chars} more characters]"
        return value
    if isinstance(value, dict):
        return {k: truncate(v, max_chars, max_items) for k, v in value.items()}
    if isinstance(value, list):
        items = [truncate(v, max_chars, max_items) for v in value[:max_items]]
        if len(value) > max_items:
            items.append(f"... [{len(value) - max_items} more items]")
        return items
    return value
