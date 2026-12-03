"""Reading and writing the YAML files of a collection.

Reading takes each scalar as the text written in the file, so `value: 010` is
the string `010` and what you see is what gets sent. The models turn that text
into booleans and numbers where a field is one.

Writing goes through ruamel's round-trip tree, which keeps comments, key order
and quoting. A new file is written in a fixed style: block style, two-space
indent, keys in the model's order, multi-line text as literal blocks, no
anchors. A change to an existing file is applied to its tree key by key, so
only the lines that changed are different afterwards.
"""
# ruamel.yaml's tree types are only partly annotated.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false, reportMissingTypeStubs=false

import difflib
import io
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, cast

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.error import YAMLError
from ruamel.yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode
from ruamel.yaml.scalarstring import (
    DoubleQuotedScalarString,
    FoldedScalarString,
    LiteralScalarString,
)

from stelle.core.errors import StelleError

Plain = str | int | float | bool | None | list["Plain"] | dict[str, "Plain"]
"""What a file holds once parsed: text, numbers, booleans, lists and mappings."""

NULL_TAG = "tag:yaml.org,2002:null"
MAX_DEPTH = 50
LF = "\n"
CRLF = "\r\n"


def invalid_file(name: str, problem: str) -> StelleError:
    return StelleError(
        "invalid_collection_file",
        f"{name} can't be read: {problem}. Fix the file and try again.",
    )


def _no_aliases(*_: object) -> bool:
    """Write a value that appears twice out twice, with no anchors."""
    return True


def _yaml() -> YAML:
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.width = 2**20  # never fold a long line: folding would spread one edit over several
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.allow_unicode = True
    yaml.default_flow_style = False
    yaml.representer.ignore_aliases = _no_aliases
    return yaml


def _problem(exc: YAMLError) -> str:
    """Where the YAML went wrong and why, without quoting the file."""
    mark = getattr(exc, "problem_mark", None)
    problem = getattr(exc, "problem", None) or "it isn't valid YAML"
    if mark is not None:
        return f"line {mark.line + 1}, column {mark.column + 1}: {problem}"
    return str(problem)


def read(text: str, name: str) -> dict[str, Plain]:
    """Parse one file into plain data. `name` is the file's path, for error messages."""
    try:
        node = _yaml().compose(io.StringIO(text))
    except YAMLError as exc:
        raise invalid_file(name, _problem(exc)) from None
    if node is None:
        return {}
    if not isinstance(node, MappingNode):
        raise invalid_file(name, "the top level has to be a mapping of keys to values")
    return cast(dict[str, Plain], _plain(node, name, 0, set()))


def _plain(node: Node, name: str, depth: int, open_nodes: set[int]) -> Plain:
    if depth > MAX_DEPTH:
        raise invalid_file(name, f"it's nested more than {MAX_DEPTH} levels deep")
    if isinstance(node, ScalarNode):
        if node.tag == NULL_TAG and not node.style:
            return None
        value = cast(str, node.value)
        if node.style == ">":
            # ruamel marks where a folded scalar was folded with a BEL, to fold it the
            # same way when writing. It isn't part of the text.
            value = value.replace("\a", "")
        return value
    if id(node) in open_nodes:
        raise invalid_file(name, "an alias refers to its own parent")
    open_nodes = open_nodes | {id(node)}
    if isinstance(node, SequenceNode):
        return [_plain(item, name, depth + 1, open_nodes) for item in node.value]
    if isinstance(node, MappingNode):
        out: dict[str, Plain] = {}
        for key_node, value_node in node.value:
            if not isinstance(key_node, ScalarNode):
                raise invalid_file(name, f"line {key_node.start_mark.line + 1}: keys must be text")
            key = cast(str, key_node.value)
            if key in out:
                raise invalid_file(
                    name, f"line {key_node.start_mark.line + 1}: the key {key!r} is there twice"
                )
            out[key] = _plain(value_node, name, depth + 1, open_nodes)
        return out
    raise invalid_file(name, "it holds something that isn't text, a list or a mapping")


def newline_of(text: str) -> str:
    """CRLF if that's what the file uses, else LF."""
    return CRLF if CRLF in text and LF not in text.replace(CRLF, "") else LF


_LINE_BREAKS = frozenset("\x85\u2028\u2029")


def _literal_ok(text: str) -> bool:
    """Whether `text` can be written as a literal block and read back unchanged."""
    if LF not in text or text.strip(LF) == "":
        return False
    for line in text.split(LF):
        # A line of only spaces, or one ending in a space, is easy to lose in an editor
        # and YAML reads a spaces-only line as part of the indent.
        if line.endswith((" ", "\t")):
            return False
    if text[0] in " \t\n":
        return False
    return all(_printable(c) for c in text)


def _printable(c: str) -> bool:
    code = ord(c)
    if c in "\n\t":
        return True
    if c in _LINE_BREAKS or c == "\ufeff":
        return False
    return (
        0x20 <= code <= 0x7E
        or 0xA0 <= code <= 0xD7FF
        or 0xE000 <= code <= 0xFFFD
        or 0x10000 <= code <= 0x10FFFF
    )


def _node(value: Plain) -> Any:
    """Plain data as ruamel tree nodes, in the style new files are written in."""
    if isinstance(value, dict):
        out = CommentedMap()
        for key, item in value.items():
            out[key] = _node(item)
        return out
    if isinstance(value, list):
        seq = CommentedSeq()
        for item in value:
            seq.append(_node(item))
        return seq
    if isinstance(value, str):
        if _literal_ok(value):
            return LiteralScalarString(value)
        if not all(_printable(c) and c != "\n" for c in value):
            # Line breaks and control characters are only safe as escapes.
            return DoubleQuotedScalarString(value)
    return value


@dataclass
class Document:
    """One file as a tree that remembers its comments, order and line endings."""

    tree: CommentedMap
    newline: str = LF

    @classmethod
    def new(cls, data: dict[str, Plain]) -> "Document":
        return cls(tree=_node(data))

    @classmethod
    def parse(cls, text: str, name: str) -> "Document":
        try:
            tree = _yaml().load(io.StringIO(text))
        except YAMLError as exc:
            raise invalid_file(name, _problem(exc)) from None
        if tree is None:
            tree = CommentedMap()
        if not isinstance(tree, CommentedMap):
            raise invalid_file(name, "the top level has to be a mapping of keys to values")
        return cls(tree=tree, newline=newline_of(text))

    def render(self) -> str:
        buffer = io.StringIO()
        _yaml().dump(self.tree, buffer)
        text = buffer.getvalue()
        if not self.tree:
            text = ""
        return text.replace(LF, CRLF) if self.newline == CRLF else text

    def update(self, old: dict[str, Plain], new: dict[str, Plain]) -> None:
        """Change the tree from holding `old` to holding `new`, touching only what differs.

        `old` and `new` list their keys in the order new files use, which is where an
        added key goes.
        """
        _update_map(self.tree, old, new)


def _update_map(tree: CommentedMap, old: dict[str, Plain], new: dict[str, Plain]) -> None:
    for key in old:
        if key not in new and key in tree:
            del tree[key]
    order = list(new)
    for index, key in enumerate(order):
        value = new[key]
        if key in tree and key in old:
            if old[key] != value:
                _update_value(tree, key, old[key], value)
        elif key in tree:
            # The file spells out a default. Replace it only if the value really differs.
            tree[key] = _node(value)
        else:
            tree.insert(_position(tree, order[:index]), key, _node(value))


def _position(tree: CommentedMap, before: list[str]) -> int:
    """Where a new key goes: after the last key in `before` that the file has."""
    keys = list(tree)
    for key in reversed(before):
        if key in tree:
            return keys.index(key) + 1
    return 0


def _update_value(parent: Any, key: Any, old: Plain, new: Plain) -> None:
    current = parent[key]
    if isinstance(old, dict) and isinstance(new, dict) and isinstance(current, CommentedMap):
        _update_map(current, old, new)
    elif (
        isinstance(old, list)
        and isinstance(new, list)
        and isinstance(current, CommentedSeq)
        and len(current) == len(old)
    ):
        _update_seq(current, old, new)
    else:
        node = _node(new)
        if (
            type(node) is str
            and isinstance(parent, CommentedMap)
            and isinstance(current, LiteralScalarString | FoldedScalarString)
        ):
            # ruamel gives a new value the style of the one it replaces. That keeps the
            # file's quotes, which is wanted, but it would also write one line of text
            # as a block.
            OrderedDict.__setitem__(parent, key, node)
        else:
            parent[key] = node


def _update_seq(tree: CommentedSeq, old: list[Plain], new: list[Plain]) -> None:
    # Keep the items both lists start and end with, so adding or removing one row
    # touches only that row.
    head = 0
    while head < len(old) and head < len(new) and old[head] == new[head]:
        head += 1
    tail = 0
    while tail < len(old) - head and tail < len(new) - head and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    old_middle = old[head : len(old) - tail]
    new_middle = new[head : len(new) - tail]
    if len(old_middle) == len(new_middle):
        for offset, (before, after) in enumerate(zip(old_middle, new_middle, strict=True)):
            if before != after:
                _update_value(tree, head + offset, before, after)
        return
    for _ in old_middle:
        del tree[head]
    for offset, item in enumerate(new_middle):
        tree.insert(head + offset, _node(item))


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _shifted(line: str, by: int) -> str:
    if by > 0 and line.strip():
        return " " * by + line
    if by < 0:
        return line[min(-by, _indent(line)) :]
    return line


def merge_lines(original: str, tidied: str, changed: str) -> str | None:
    """Apply the change from `tidied` to `changed` to `original`, line by line.

    ruamel keeps comments, order and quoting, but it writes its own spacing: a list a
    person indented by four comes back indented by two. `tidied` is `original` as ruamel
    writes it back unchanged, and `changed` is the same tree after an edit. Taking only
    the lines that differ between those two, and every other line from `original`,
    leaves a hand-written file as it was apart from the edit. New lines are moved to the
    indent the lines around them have.

    Returns None when ruamel's rendering doesn't line up with the original. The caller
    has to check that the result reads as the data it meant to write.
    """
    theirs = original.splitlines(keepends=True)
    base = tidied.splitlines(keepends=True)
    new = changed.splitlines(keepends=True)
    if len(theirs) != len(base):
        return None
    out: list[str] = []
    shift = 0
    matcher = difflib.SequenceMatcher(a=base, b=new, autojunk=False)
    for tag, a1, a2, b1, b2 in matcher.get_opcodes():
        if tag == "equal":
            out.extend(theirs[a1:a2])
            reference = range(a2 - 1, a1 - 1, -1)
        else:
            reference = range(a1, a2)
        for index in reference:
            if base[index].strip():
                shift = _indent(theirs[index]) - _indent(base[index])
                break
        if tag != "equal":
            out.extend(_shifted(line, shift) for line in new[b1:b2])
    return "".join(out)
