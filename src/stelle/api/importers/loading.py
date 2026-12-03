"""Reading import files safely: a size limit, JSON, and YAML without building objects.

YAML is read with ruamel's composer, the same way collection files are, so no tag
can build a Python object. Scalars then get the plain type YAML 1.2 gives them,
because an OpenAPI example of `5` should stay a number. An alias is followed
once per use, with a limit on the total, so a file can't expand without end.

Error messages name the file and the place, and never quote the content.
"""
# ruamel.yaml's node types are only partly annotated.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false, reportMissingTypeStubs=false

import io
import json
import math
from pathlib import Path
from typing import cast

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError
from ruamel.yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from stelle.core.errors import StelleError

MAX_BYTES = 20 * 1024**2
MAX_DEPTH = 200
MAX_NODES = 2_000_000

Data = str | int | float | bool | None | list["Data"] | dict[str, "Data"]


def failed(label: str, problem: str) -> StelleError:
    return StelleError("import_failed", f"{label} can't be imported: {problem}.")


def read_text(path: Path, label: str) -> str:
    """The file as text. Refused over 20 MB or when it isn't UTF-8."""
    try:
        size = path.stat().st_size
        if size > MAX_BYTES:
            raise failed(label, f"it's {size / 1024**2:.1f} MB, over the 20 MB limit")
        data = path.read_bytes()
    except OSError as exc:
        raise failed(label, f"it can't be read ({exc.strerror or type(exc).__name__})") from None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise failed(label, f"byte {exc.start} isn't UTF-8 text") from None


def parse(text: str, label: str) -> Data:
    """JSON when the text starts like JSON, YAML otherwise."""
    if text.lstrip()[:1] in ("{", "["):
        return parse_json(text, label)
    return parse_yaml(text, label)


def parse_json(text: str, label: str) -> Data:
    try:
        return cast(Data, json.loads(text, parse_constant=_no_constant))
    except json.JSONDecodeError as exc:
        raise failed(label, f"line {exc.lineno}, column {exc.colno}: {exc.msg}") from None
    except ValueError as exc:
        raise failed(label, str(exc)) from None
    except RecursionError:
        raise failed(label, "it's nested too deeply") from None


def _no_constant(name: str) -> object:
    raise ValueError(f"{name} isn't a JSON value")


def parse_yaml(text: str, label: str) -> Data:
    yaml = YAML(typ="rt")
    try:
        node = yaml.compose(io.StringIO(text))
    except YAMLError as exc:
        # Only the place: ruamel's own message can quote the text it stopped at.
        mark = getattr(exc, "problem_mark", None)
        if mark is not None:
            raise failed(
                label, f"line {mark.line + 1}, column {mark.column + 1} isn't valid YAML"
            ) from None
        raise failed(label, "it isn't valid YAML") from None
    except RecursionError:
        raise failed(label, "it's nested too deeply") from None
    if node is None:
        return None
    return _Converter(label).convert(node)


_INT = "tag:yaml.org,2002:int"
_FLOAT = "tag:yaml.org,2002:float"
_BOOL = "tag:yaml.org,2002:bool"
_NULL = "tag:yaml.org,2002:null"


class _Converter:
    def __init__(self, label: str) -> None:
        self.label = label
        self.count = 0

    def convert(self, root: Node) -> Data:
        # Iterative, so depth is checked here and not by Python's stack.
        out: list[Data] = [None]
        stack: list[tuple[Node, list[Data] | dict[str, Data], str | int, int, frozenset[int]]] = [
            (root, out, 0, 0, frozenset())
        ]
        while stack:
            node, parent, key, depth, open_nodes = stack.pop()
            self.count += 1
            if self.count > MAX_NODES:
                raise failed(self.label, "it expands to too many values, through aliases")
            if depth > MAX_DEPTH:
                line = node.start_mark.line + 1
                raise failed(self.label, f"line {line}: it's nested more than {MAX_DEPTH} deep")
            value: Data
            if isinstance(node, ScalarNode):
                value = self._scalar(node)
            elif id(node) in open_nodes:
                line = node.start_mark.line + 1
                raise failed(self.label, f"line {line}: an alias refers to its own parent")
            elif isinstance(node, SequenceNode):
                items: list[Data] = [None] * len(node.value)
                inner = open_nodes | {id(node)}
                for index in reversed(range(len(node.value))):
                    stack.append((node.value[index], items, index, depth + 1, inner))
                value = items
            elif isinstance(node, MappingNode):
                mapping: dict[str, Data] = {}
                inner = open_nodes | {id(node)}
                pending: list[tuple[Node, str]] = []
                for key_node, value_node in node.value:
                    if not isinstance(key_node, ScalarNode):
                        line = key_node.start_mark.line + 1
                        raise failed(self.label, f"line {line}: a key isn't text")
                    name = str(key_node.value)
                    if name == "<<":
                        line = key_node.start_mark.line + 1
                        raise failed(self.label, f"line {line}: merge keys aren't supported")
                    mapping[name] = None
                    pending.append((value_node, name))
                for value_node, name in reversed(pending):
                    stack.append((value_node, mapping, name, depth + 1, inner))
                value = mapping
            else:
                raise failed(self.label, "it holds something that isn't text, a list or a mapping")
            if isinstance(parent, list):
                parent[cast(int, key)] = value
            else:
                parent[cast(str, key)] = value
        return out[0]

    def _scalar(self, node: ScalarNode) -> Data:
        text = cast(str, node.value)
        if node.style:  # quoted or a block: always text
            return text
        tag = node.tag
        if tag == _NULL:
            return None
        if tag == _BOOL:
            return text.lower() in ("true", "yes", "on")
        if tag == _INT:
            try:
                return int(text.replace("_", ""), 0)
            except ValueError:
                return text
        if tag == _FLOAT:
            lowered = text.lower()
            if lowered in (".inf", "+.inf"):
                return math.inf
            if lowered == "-.inf":
                return -math.inf
            if lowered == ".nan":
                return text
            try:
                return float(text.replace("_", ""))
            except ValueError:
                return text
        return text


def where(path: list[str | int]) -> str:
    """A place in a document, like `item[2].request.url`."""
    out = ""
    for part in path:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}" if out else part
    return out or "the top level"
