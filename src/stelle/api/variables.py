"""Variables in requests: `{{name}}`, dynamic values and secret references.

Resolving a text gives a `Resolved`: its literal parts and the secrets it refers
to, by name. No secret value is read here. The engine reads them when it sends,
through the core's `Secrets.resolve()`, and everything kept afterwards is built
from the masked form, where each secret is `secret:<name>`.
"""

import random
import re
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from stelle.api.models import VARIABLE_NAME
from stelle.core.errors import StelleError
from stelle.core.redact import SECRET_REF_PREFIX

SECRET_NAME = r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}"
TEMPLATE = re.compile(
    r"\{\{\s*(?:secret:(?P<secret>" + SECRET_NAME + r")"
    r"|\$(?P<dynamic>[A-Za-z][A-Za-z0-9]{0,39})"
    r"|(?P<name>" + VARIABLE_NAME + r"))\s*\}\}"
)
WHOLE_SECRET = re.compile(r"^secret:(" + SECRET_NAME + r")\Z")
"""A value that is nothing but `secret:<name>`, the way the rest of Stelle refers to secrets."""

MAX_DEPTH = 20


@dataclass(frozen=True)
class SecretPart:
    name: str

    @property
    def reference(self) -> str:
        return f"{SECRET_REF_PREFIX}{self.name}"


def _same(text: str) -> str:
    return text


@dataclass(frozen=True)
class Resolved:
    """A text with its variables filled in and its secrets still as names."""

    parts: tuple[str | SecretPart, ...] = ()

    @classmethod
    def of(cls, text: str) -> "Resolved":
        return cls((text,)) if text else cls()

    @property
    def secrets(self) -> frozenset[str]:
        return frozenset(p.name for p in self.parts if isinstance(p, SecretPart))

    def masked(self, encode: Callable[[str], str] = _same) -> str:
        """The text with each secret as `secret:<name>`. Safe to store and show."""
        return "".join(p.reference if isinstance(p, SecretPart) else encode(p) for p in self.parts)

    def reveal(self, values: Mapping[str, str], encode: Callable[[str], str] = _same) -> str:
        """The text as it's sent. `values` maps each secret's name to its value."""
        return "".join(
            encode(values[p.name]) if isinstance(p, SecretPart) else encode(p) for p in self.parts
        )

    def __add__(self, other: "Resolved") -> "Resolved":
        return Resolved(_join([*self.parts, *other.parts]))


def _join(parts: list[str | SecretPart]) -> tuple[str | SecretPart, ...]:
    out: list[str | SecretPart] = []
    for part in parts:
        if isinstance(part, str):
            if not part:
                continue
            if out and isinstance(out[-1], str):
                out[-1] += part
                continue
        out.append(part)
    return tuple(out)


def _dynamic(name: str) -> str | None:
    match name:
        case "uuid":
            return str(uuid.uuid4())
        case "timestamp":
            return str(int(time.time()))
        case "isoTimestamp":
            now = datetime.now(UTC)
            return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"
        case "randomInt":
            return str(random.randint(0, 1000))
        case _:
            return None


DYNAMIC_NAMES = ("uuid", "timestamp", "isoTimestamp", "randomInt")


@dataclass(frozen=True)
class Layer:
    """One place variables come from, with the name used for it in messages."""

    label: str
    variables: Mapping[str, str]


class Scope:
    """Variables from every level, later levels winning."""

    def __init__(self, layers: list[Layer]) -> None:
        self.layers = layers
        self._merged: dict[str, tuple[str, str]] = {}
        for layer in layers:
            for name, value in layer.variables.items():
                self._merged[name] = (value, layer.label)

    def names(self) -> list[str]:
        return sorted(self._merged)

    def resolve(self, text: str, field: str) -> Resolved:
        """Fill in `text`. `field` says where it is, for the error when a variable is missing."""
        return self._resolve(text, field, ())

    def _resolve(self, text: str, field: str, stack: tuple[str, ...]) -> Resolved:
        whole = WHOLE_SECRET.match(text)
        if whole:
            return Resolved((SecretPart(whole.group(1)),))
        parts: list[str | SecretPart] = []
        position = 0
        for match in TEMPLATE.finditer(text):
            parts.append(text[position : match.start()])
            position = match.end()
            if secret := match.group("secret"):
                parts.append(SecretPart(secret))
            elif dynamic := match.group("dynamic"):
                value = _dynamic(dynamic)
                if value is None:
                    raise StelleError(
                        "variable_not_found",
                        f"{{{{${dynamic}}}}} in {field} isn't a dynamic value Stelle knows. "
                        f"Use one of {', '.join('$' + n for n in DYNAMIC_NAMES)}.",
                    )
                parts.append(value)
            else:
                parts.extend(self._variable(match.group("name"), field, stack))
        parts.append(text[position:])
        return Resolved(_join(parts))

    def _variable(
        self, name: str, field: str, stack: tuple[str, ...]
    ) -> tuple[str | SecretPart, ...]:
        if name not in self._merged:
            where = ", ".join(layer.label for layer in self.layers) or "anywhere"
            raise StelleError(
                "variable_not_found",
                f"The variable {{{{{name}}}}} in {field} isn't defined. Stelle looked in "
                f"{where}. Define it, pick another environment, or fix the name.",
            )
        if name in stack or len(stack) >= MAX_DEPTH:
            chain = " -> ".join([*stack, name])
            raise StelleError(
                "variable_cycle",
                f"The variable {{{{{name}}}}} in {field} refers back to itself ({chain}). "
                "Change one of them so the chain ends.",
            )
        value, label = self._merged[name]
        return self._resolve(value, f"the variable {name} from {label}", (*stack, name)).parts


def references(text: str) -> frozenset[str]:
    """The secrets `text` names directly, without resolving any variable."""
    whole = WHOLE_SECRET.match(text)
    if whole:
        return frozenset({whole.group(1)})
    return frozenset(m.group("secret") for m in TEMPLATE.finditer(text) if m.group("secret"))
