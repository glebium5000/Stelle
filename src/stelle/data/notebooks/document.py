"""Notebook files: Markdown with fenced code cells, read and written without loss.

A notebook is split into segments. A `Cell` is a fenced code block whose
language is `sql`, `python` or `vega-lite`. Everything else is `Prose`,
including fenced blocks in other languages. Each segment keeps the exact text
it was read from, so joining the segments gives the file back byte for byte:
line endings, blank lines, indentation and attributes Stelle doesn't know.

An edit rebuilds only the segment it touches and leaves the rest alone.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Final

CELL_LANGUAGES: Final = ("sql", "python", "vega-lite")

BOM: Final = "﻿"

_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+")
_OPENER = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$", re.DOTALL)
_INFO = re.compile(
    r"^(?P<lead>[ \t]*)(?P<lang>[^\s{]*)(?P<gap>[ \t]*)(?:\{(?P<attrs>[^{}]*)\})?(?P<tail>.*)$",
    re.DOTALL,
)
_TOKEN = re.compile(r"""[^\s=]+=(?:"[^"]*"|'[^']*')|\S+""")
_CELL_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}\Z")
_BARE_VALUE = re.compile(r"^[^\s\"'{}=]+\Z")


def split_lines(text: str) -> list[str]:
    """Lines with their endings kept. Only `\\n`, `\\r\\n` and `\\r` end a line, as in Markdown."""
    return _LINE.findall(text)


def split_ending(line: str) -> tuple[str, str]:
    """A line's content and its ending, which is empty on the last line of a file without one."""
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith(("\n", "\r")):
        return line[:-1], line[-1]
    return line, ""


def is_blank(text: str) -> bool:
    return not text.strip()


def valid_cell_id(value: str) -> bool:
    """Ids are names SQL and Python can both use unquoted."""
    return _CELL_ID.match(value) is not None


@dataclass(frozen=True)
class Prose:
    """Markdown between cells, exactly as written."""

    raw: str
    key: str = ""

    @cached_property
    def _parts(self) -> tuple[str, str, str]:
        lines = split_lines(self.raw)
        start = 0
        while start < len(lines) and is_blank(lines[start]):
            start += 1
        end = len(lines)
        while end > start and is_blank(lines[end - 1]):
            end -= 1
        return "".join(lines[:start]), "".join(lines[start:end]), "".join(lines[end:])

    @property
    def blank(self) -> bool:
        return is_blank(self.raw)

    @property
    def text(self) -> str:
        """The prose without the blank lines around it, with `\\n` line endings."""
        core = self._parts[1]
        lines = [split_ending(line)[0] for line in split_lines(core)]
        return "\n".join(lines)

    def with_text(self, text: str, newline: str) -> "Prose":
        """The prose with new text and the same blank lines around it."""
        lead, core, trail = self._parts
        if text == self.text:
            return self
        lines = _normal_lines(text)
        while lines and is_blank(lines[0]):
            lines.pop(0)
        while lines and is_blank(lines[-1]):
            lines.pop()
        if not lines:
            # Nothing left: keep one run of blank lines, so cells don't run together.
            return Prose(lead or trail, self.key)
        last_ending = split_ending(split_lines(core)[-1])[1] if core else newline
        body = newline.join(lines) + last_ending
        return Prose(lead + body + trail, self.key)


@dataclass(frozen=True)
class Cell:
    """A fenced code block in one of the cell languages."""

    opener: str
    """The opening fence line, with its line ending."""

    body: str
    """Every line between the fences, as written."""

    closer: str
    """The closing fence line. Empty when the file ends before the fence is closed."""

    key: str = ""

    @property
    def raw(self) -> str:
        return self.opener + self.body + self.closer

    @cached_property
    def _fence(self) -> tuple[str, str, str]:
        match = _OPENER.match(split_ending(self.opener)[0])
        if match is None:
            raise ValueError("a cell has to start with a code fence")
        return match[1], match[2], match[3]

    @property
    def indent(self) -> str:
        return self._fence[0]

    @property
    def fence(self) -> str:
        return self._fence[1]

    @property
    def info(self) -> str:
        """Everything after the fence on the opening line."""
        return self._fence[2]

    @cached_property
    def _info(self) -> tuple[str, str, str, tuple[str, ...] | None, str]:
        match = _INFO.match(self.info)
        assert match is not None
        attrs = match["attrs"]
        tokens = None if attrs is None else tuple(_TOKEN.findall(attrs))
        return match["lead"], match["lang"], match["gap"], tokens, match["tail"]

    @property
    def language(self) -> str:
        return self._info[1].lower()

    @property
    def tokens(self) -> tuple[str, ...]:
        """The attributes inside the braces, as written."""
        return self._info[3] or ()

    @property
    def id(self) -> str | None:
        for token in self.tokens:
            if token.startswith("#") and len(token) > 1:
                return token[1:]
        return None

    @property
    def attrs(self) -> dict[str, str]:
        """`key=value` attributes, with quotes removed. Later ones win."""
        found: dict[str, str] = {}
        for token in self.tokens:
            name, eq, value = token.partition("=")
            if not eq or name.startswith(("#", ".")):
                continue
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            found[name] = value
        return found

    @property
    def data(self) -> str | None:
        """The cell a chart draws, from its `data=` attribute."""
        return self.attrs.get("data")

    @cached_property
    def source(self) -> str:
        """The code, without the fence's indentation, with `\\n` line endings."""
        width = len(self.indent)
        out: list[str] = []
        for line in split_lines(self.body):
            content = split_ending(line)[0]
            strip = 0
            while strip < width and strip < len(content) and content[strip] == " ":
                strip += 1
            out.append(content[strip:])
        return "\n".join(out)

    def with_source(self, source: str, newline: str) -> "Cell":
        """The cell with new code. The fence grows if the code holds a line that would close it."""
        lines = _normal_lines(source)
        if "\n".join(lines) == self.source:
            return self
        ending = split_ending(self.opener)[1] or newline
        fence = self.fence
        char = fence[0]
        longest = 0
        for line in lines:
            stripped = line.lstrip(" ")
            run = len(stripped) - len(stripped.lstrip(char))
            if run >= len(fence) and is_blank(stripped[run:]):
                longest = max(longest, run)
        if longest:
            fence = char * (longest + 1)
        opener = self.indent + fence + self.info + ending
        body = "".join((self.indent + line if line else "") + ending for line in lines)
        if self.closer:
            content, closer_ending = split_ending(self.closer)
            stripped = content.lstrip(" ")
            closer_indent = content[: len(content) - len(stripped)]
            closer = closer_indent + fence + stripped.lstrip(char) + closer_ending
        else:
            closer = self.indent + fence + ending
        return Cell(opener, body, closer, self.key)

    def _with_info(self, language: str, tokens: Sequence[str]) -> "Cell":
        lead, _, gap, old_tokens, tail = self._info
        block = "{" + " ".join(tokens) + "}" if tokens else ""
        if old_tokens is None:
            # No braces before: they go right after the language, ahead of anything else.
            info = lead + language + (" " + block if block else "") + gap + tail
        elif block:
            info = lead + language + (gap or " ") + block + tail
        else:
            info = lead + language + (gap if tail else "") + tail
        if info == self.info:
            return self
        opener = self.indent + self.fence + info + split_ending(self.opener)[1]
        return Cell(opener, self.body, self.closer, self.key)

    def with_language(self, language: str) -> "Cell":
        return self._with_info(language, self.tokens)

    def with_id(self, cell_id: str | None) -> "Cell":
        """The cell with a new id, or none. Other attributes stay where they are."""
        tokens = list(self.tokens)
        index = next((i for i, t in enumerate(tokens) if t.startswith("#") and len(t) > 1), None)
        if cell_id is None:
            if index is None:
                return self
            del tokens[index]
        elif index is None:
            tokens.insert(0, f"#{cell_id}")
        else:
            tokens[index] = f"#{cell_id}"
        return self._with_info(self._info[1], tokens)

    def with_attr(self, name: str, value: str | None) -> "Cell":
        """The cell with one `key=value` attribute set or removed."""
        tokens = list(self.tokens)
        index = next(
            (i for i, t in enumerate(tokens) if "=" in t and t.partition("=")[0] == name), None
        )
        if value is None:
            if index is None:
                return self
            del tokens[index]
        else:
            written = value if _BARE_VALUE.match(value) else '"' + value.replace('"', "'") + '"'
            if index is None:
                tokens.append(f"{name}={written}")
            else:
                tokens[index] = f"{name}={written}"
        return self._with_info(self._info[1], tokens)


Segment = Prose | Cell


def _normal_lines(text: str) -> list[str]:
    """Text from an editor as lines, whatever line endings it came with."""
    if not text:
        return []
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _is_cell_info(info: str) -> bool:
    match = _INFO.match(info)
    return match is not None and match["lang"].lower() in CELL_LANGUAGES


def _scan(text: str) -> list[Segment]:
    """Split text into prose and cells. Every line lands in exactly one segment."""
    lines = split_lines(text)
    segments: list[Segment] = []
    prose: list[str] = []

    def flush() -> None:
        if prose:
            segments.append(Prose("".join(prose)))
            prose.clear()

    index = 0
    while index < len(lines):
        match = _OPENER.match(split_ending(lines[index])[0])
        # A backtick fence can't have backticks in its info string: that's inline code.
        if match is None or (match[2][0] == "`" and "`" in match[3]):
            prose.append(lines[index])
            index += 1
            continue
        char, length = match[2][0], len(match[2])
        closing = re.compile(rf"^ {{0,3}}{re.escape(char)}{{{length},}}[ \t]*$")
        end = index + 1
        while end < len(lines) and not closing.match(split_ending(lines[end])[0]):
            end += 1
        closer = lines[end] if end < len(lines) else ""
        if _is_cell_info(match[3]):
            flush()
            segments.append(Cell(lines[index], "".join(lines[index + 1 : end]), closer))
        else:
            # A code block in another language, or none, is part of the prose.
            prose.extend(lines[index : end + 1])
        index = end + 1
    flush()
    return segments


def _dominant_newline(text: str) -> str:
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    cr = text.count("\r") - crlf
    if crlf > lf and crlf >= cr:
        return "\r\n"
    if cr > lf and cr > crlf:
        return "\r"
    return "\n"


@dataclass(frozen=True)
class Document:
    """A notebook as segments. Immutable: every edit returns a new document."""

    segments: tuple[Segment, ...]
    bom: bool = False
    next_key: int = 1

    @classmethod
    def parse(cls, text: str) -> "Document":
        bom = text.startswith(BOM)
        return _keyed(cls((), bom=bom), _scan(text[1:] if bom else text), ())

    @classmethod
    def from_bytes(cls, data: bytes) -> "Document":
        """Read a file's bytes. Bytes that aren't UTF-8 survive a save unchanged."""
        return cls.parse(data.decode("utf-8", errors="surrogateescape"))

    def reload(self, data: bytes) -> "Document":
        """The file read again after it changed on disk. Segments that are still there keep
        their keys."""
        text = data.decode("utf-8", errors="surrogateescape")
        bom = text.startswith(BOM)
        base = replace(self, bom=bom)
        return _keyed(base, _scan(text[1:] if bom else text), self.segments)

    @cached_property
    def text(self) -> str:
        return "".join(s.raw for s in self.segments)

    def to_bytes(self) -> bytes:
        return ((BOM if self.bom else "") + self.text).encode("utf-8", errors="surrogateescape")

    @cached_property
    def newline(self) -> str:
        """The line ending most of the file uses. New lines are written with it."""
        return _dominant_newline(self.text)

    @property
    def cells(self) -> list[Cell]:
        return [s for s in self.segments if isinstance(s, Cell)]

    def index_of(self, key: str) -> int:
        for index, segment in enumerate(self.segments):
            if segment.key == key:
                return index
        raise KeyError(key)

    def get(self, key: str) -> Segment:
        return self.segments[self.index_of(key)]

    def cell(self, key: str) -> Cell:
        segment = self.get(key)
        if not isinstance(segment, Cell):
            raise KeyError(key)
        return segment

    def cell_by_id(self, cell_id: str) -> Cell | None:
        """The first cell with this id. Ids compare without case, as SQL names do."""
        wanted = cell_id.lower()
        for cell in self.cells:
            if cell.id is not None and cell.id.lower() == wanted:
                return cell
        return None

    def unused_id(self) -> str:
        """The next free readable id: `cell_1`, `cell_2` and so on."""
        used = {c.id.lower() for c in self.cells if c.id}
        number = 1
        while f"cell_{number}" in used:
            number += 1
        return f"cell_{number}"

    # Edits. Each one changes the lines of one segment and returns a new document.

    def _replace(self, index: int, raws: Iterable[str]) -> "Document":
        before = [s.raw for s in self.segments[:index]]
        after = [s.raw for s in self.segments[index + 1 :]]
        return _keyed(self, _scan("".join([*before, *raws, *after])), self.segments)

    def set_source(self, key: str, source: str) -> "Document":
        index = self.index_of(key)
        cell = self.cell(key)
        changed = cell.with_source(source, self.newline)
        return self if changed is cell else self._replace(index, [changed.raw])

    def set_id(self, key: str, cell_id: str | None) -> "Document":
        index = self.index_of(key)
        cell = self.cell(key)
        changed = cell.with_id(cell_id)
        return self if changed is cell else self._replace(index, [changed.raw])

    def set_data(self, key: str, data: str | None) -> "Document":
        index = self.index_of(key)
        cell = self.cell(key)
        changed = cell.with_attr("data", data)
        return self if changed is cell else self._replace(index, [changed.raw])

    def set_language(self, key: str, language: str) -> "Document":
        index = self.index_of(key)
        cell = self.cell(key)
        changed = cell.with_language(language)
        return self if changed is cell else self._replace(index, [changed.raw])

    def set_prose(self, key: str, text: str) -> "Document":
        index = self.index_of(key)
        segment = self.segments[index]
        if not isinstance(segment, Prose):
            raise KeyError(key)
        changed = segment.with_text(text, self.newline)
        if changed is segment:
            return self
        if changed.blank:
            return self._remove(index, keep=changed.raw)
        return self._replace(index, [changed.raw])

    def delete(self, key: str) -> "Document":
        return self._remove(self.index_of(key), keep="")

    def _remove(self, index: int, *, keep: str) -> "Document":
        before = "".join(s.raw for s in self.segments[:index])
        after = keep + "".join(s.raw for s in self.segments[index + 1 :])
        # Don't leave two blank lines where there was one on each side.
        lines = split_lines(after)
        if lines and is_blank(lines[0]) and (not before or _ends_with_blank_line(before)):
            after = "".join(lines[1:])
        if not after:
            # The last thing in the file went: the blank lines that set it apart go too.
            kept = split_lines(before)
            while kept and is_blank(kept[-1]):
                kept.pop()
            before = "".join(kept)
        return _keyed(self, _scan(before + after), self.segments)

    def insert_cell(
        self,
        index: int,
        *,
        language: str,
        source: str = "",
        cell_id: str | None = None,
        data: str | None = None,
    ) -> "Document":
        """Add a cell before the segment at `index`; `len(segments)` puts it at the end."""
        newline = self.newline
        cell = Cell("```" + language + newline, "", "```" + newline)
        if cell_id is not None:
            cell = cell.with_id(cell_id)
        if data is not None:
            cell = cell.with_attr("data", data)
        cell = cell.with_source(source, newline)
        return self._insert(index, cell.raw)

    def insert_prose(self, index: int, text: str) -> "Document":
        newline = self.newline
        lines = _normal_lines(text)
        while lines and is_blank(lines[0]):
            lines.pop(0)
        while lines and is_blank(lines[-1]):
            lines.pop()
        if not lines:
            return self
        return self._insert(index, newline.join(lines) + newline)

    def _insert(self, index: int, block: str) -> "Document":
        newline = self.newline
        before = "".join(s.raw for s in self.segments[:index])
        after = "".join(s.raw for s in self.segments[index:])
        glue = ""
        if before and not before.endswith(("\n", "\r")):
            glue += newline
        if not is_blank(before) and not _ends_with_blank_line(before + glue):
            glue += newline
        tail = ""
        following = split_lines(after)
        if following and not is_blank(following[0]):
            tail = newline
        head = before + glue + block + tail
        if head.endswith("\r") and after.startswith("\n"):
            # A CR next to the following LF would read as one CRLF and swallow that line.
            head += "\n"
        return _keyed(self, _scan(head + after), self.segments)


def _ends_with_blank_line(text: str) -> bool:
    lines = split_lines(text)
    return bool(lines) and is_blank(lines[-1]) and split_ending(lines[-1])[1] != ""


def _keyed(base: Document, scanned: list[Segment], old: Sequence[Segment]) -> Document:
    """A document from freshly scanned segments, keeping the keys of segments that survived.

    An edit touches one place, so the segments before and after it are the same
    as before and keep their keys. In between, a cell keeps its key if its id
    is still there, and otherwise segments pair up in order by kind.
    """
    counter = base.next_key
    keys: list[str | None] = [None] * len(scanned)
    head = 0
    while head < min(len(old), len(scanned)) and old[head].raw == scanned[head].raw:
        keys[head] = old[head].key
        head += 1
    tail = 0
    while (
        tail < min(len(old), len(scanned)) - head and old[-1 - tail].raw == scanned[-1 - tail].raw
    ):
        keys[len(scanned) - 1 - tail] = old[len(old) - 1 - tail].key
        tail += 1
    left = list(old[head : len(old) - tail])
    middle = range(head, len(scanned) - tail)
    for j in middle:
        new = scanned[j]
        if isinstance(new, Cell) and new.id is not None:
            match = next((o for o in left if isinstance(o, Cell) and o.id == new.id), None)
            if match is not None:
                keys[j] = match.key
                left.remove(match)
    for j in middle:
        if keys[j] is not None:
            continue
        match = next((o for o in left if type(o) is type(scanned[j])), None)
        if match is not None:
            keys[j] = match.key
            # Segments pair up in order: nothing before the match is used later.
            del left[: left.index(match) + 1]
    out: list[Segment] = []
    for segment, key in zip(scanned, keys, strict=True):
        if key is None:
            key = f"c{counter}"
            counter += 1
        out.append(replace(segment, key=key))
    return Document(tuple(out), bom=base.bom, next_key=counter)
