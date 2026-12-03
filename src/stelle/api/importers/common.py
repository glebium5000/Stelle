"""Small pieces the file importers share."""

import json
import re
from typing import cast
from urllib.parse import unquote

from stelle.api.importers.draft import Draft, usable_variable
from stelle.api.importers.loading import Data, failed, where
from stelle.api.models import Row
from stelle.api.variables import DYNAMIC_NAMES

Path = list[str | int]


class Reader:
    """Typed access to parsed data, failing with the file and the place."""

    def __init__(self, label: str) -> None:
        self.label = label

    def fail(self, path: Path, problem: str) -> Exception:
        return failed(self.label, f"{where(path)}: {problem}")

    def mapping(self, value: Data, path: Path) -> dict[str, Data]:
        if not isinstance(value, dict):
            raise self.fail(path, "this should be a mapping of keys to values")
        return value

    def items(self, value: Data, path: Path) -> list[Data]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise self.fail(path, "this should be a list")
        return value

    def mappings(self, value: Data, path: Path) -> list[tuple[Path, dict[str, Data]]]:
        return [
            ([*path, i], self.mapping(item, [*path, i]))
            for i, item in enumerate(self.items(value, path))
        ]


def text(value: Data) -> str:
    """A value as the text a file would hold."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, int | float | str):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def flag(value: Data) -> bool:
    return value is True or (isinstance(value, str) and value.lower() == "true")


_DYNAMIC = re.compile(r"\{\{\s*\$([A-Za-z][A-Za-z0-9]*)\s*\}\}")
_DYNAMIC_ALIASES = {"guid": "uuid", "randomUUID": "uuid"}
_ANY_TEMPLATE = re.compile(r"\{\{\s*([^{}]*?)\s*\}\}")


def templates(value: str, draft: Draft, where: str) -> str:
    """Postman-style `{{...}}` as Stelle has it: dynamic values renamed, and anything Stelle
    can't fill in reported."""

    def dynamic(match: re.Match[str]) -> str:
        name = _DYNAMIC_ALIASES.get(match.group(1), match.group(1))
        if name not in DYNAMIC_NAMES:
            _report_once(
                draft,
                where,
                f"the dynamic value {{{{${match.group(1)}}}}}",
                "Stelle only has $uuid, $timestamp, $isoTimestamp and $randomInt",
            )
            return match.group(0)
        return "{{$" + name + "}}"

    value = _DYNAMIC.sub(dynamic, value)
    for match in _ANY_TEMPLATE.finditer(value):
        inner = match.group(1)
        if inner.startswith(("$", "secret:")) or usable_variable(inner):
            continue
        _report_once(
            draft,
            where,
            f"the variable {{{{{inner}}}}}",
            "its name has characters a Stelle variable can't, so it stays as text",
        )
    return value


def _report_once(draft: Draft, where: str, what: str, reason: str) -> None:
    for item in draft.skipped:
        if item.what == what:
            return
    draft.skip(where, what, reason)


def variables(pairs: list[tuple[str, str]], draft: Draft, where: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in pairs:
        if not usable_variable(name):
            draft.skip(
                where,
                f"the variable {name!r}",
                "the name has characters a Stelle variable can't: letters, digits, _, . and - only",
            )
            continue
        out[name] = templates(value, draft, where)
    return out


_SCHEME_AUTHORITY = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://[^/?#]*)")


def path_parameters(url: str, style: str) -> tuple[str, list[str]]:
    """`/users/:id` (style ":") or `/users/{id}` (style "{") as `/users/{{id}}`, with the names."""
    head = ""
    match = _SCHEME_AUTHORITY.match(url)
    if match:
        head = match.group(1)
    elif url.startswith("{{"):
        close = url.find("}}")
        head = url[: close + 2] if close > 0 else ""
    rest = url[len(head) :]
    path, question, query = rest.partition("?")
    names: list[str] = []

    def colon(m: re.Match[str]) -> str:
        names.append(m.group(2))
        return m.group(1) + "{{" + m.group(2) + "}}"

    def brace(m: re.Match[str]) -> str:
        names.append(m.group(1))
        return "{{" + m.group(1) + "}}"

    if style == ":":
        path = re.sub(r"(^|/):([A-Za-z_][A-Za-z0-9_.-]*)(?=/|$|;)", colon, path)
    else:
        path = re.sub(r"(?<!\{)\{([A-Za-z_][A-Za-z0-9_.-]*)\}(?!\})", brace, path)
    return head + path + question + query, names


def split_query(url: str) -> tuple[str, list[Row]]:
    """The URL without its query, and the query as rows. Values are decoded once."""
    base, question, query = url.split("#", 1)[0].partition("?")
    rows: list[Row] = []
    if question:
        for piece in query.split("&"):
            if piece:
                name, _, value = piece.partition("=")
                rows.append(Row(name=unquote(name), value=unquote(value)))
    return base, rows


def as_rows(items: list[tuple[str, str, bool]]) -> list[Row]:
    return [Row(name=n, value=v, enabled=e) for n, v, e in items]


def cast_str_dict(value: Data) -> dict[str, Data]:
    return cast(dict[str, Data], value) if isinstance(value, dict) else {}
