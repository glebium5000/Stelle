"""Matching templates to a result's columns.

Plain rules on column types, column names and, where the profiler has them
cached, distinct counts. The same columns always give the same answer.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from stelle.core.errors import StelleError
from stelle.data.charts.models import ChartTemplate, Slot, SlotGuess, SlotKind
from stelle.data.models import Column

Family = Literal["integer", "decimal", "boolean", "text", "enum", "uuid", "date", "timestamp"]

_INTEGERS = frozenset(
    {"TINYINT", "SMALLINT", "INTEGER", "INT", "BIGINT", "HUGEINT"}
    | {"UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT", "UHUGEINT"}
)
_DECIMALS = frozenset({"FLOAT", "DOUBLE", "REAL", "DECIMAL", "NUMERIC"})
_ID_WORDS = frozenset({"id", "uuid", "guid", "key", "ref", "no", "number", "code"})


@dataclass(frozen=True)
class ColumnStats:
    """What a cached profile knows about a column."""

    distinct: int | None = None
    rows: int | None = None


def family(type_: str) -> Family | None:
    """The broad kind of a DuckDB type. None for types no slot takes, such as lists."""
    upper = type_.strip().upper()
    base = upper.split("(")[0].strip()
    if base in _INTEGERS:
        return "integer"
    if base in _DECIMALS:
        return "decimal"
    if base == "BOOLEAN":
        return "boolean"
    if base in ("VARCHAR", "TEXT", "STRING", "CHAR"):
        return "text"
    if base == "ENUM":
        return "enum"
    if base == "UUID":
        return "uuid"
    if base == "DATE":
        return "date"
    if base.startswith("TIMESTAMP") or base == "DATETIME":
        return "timestamp"
    return None


_FIT: dict[SlotKind, dict[Family, float]] = {
    "temporal": {"timestamp": 2, "date": 2},
    "quantitative": {"integer": 2, "decimal": 2, "boolean": 1},
    "nominal": {"text": 2, "enum": 2, "boolean": 2, "integer": 1, "uuid": 1},
    "ordinal": {"integer": 2, "enum": 2, "text": 1},
    "id": {"text": 2, "uuid": 2, "integer": 2},
}

_FAMILY_WORDS: dict[Family, str] = {
    "integer": "a whole number",
    "decimal": "a number",
    "boolean": "true or false",
    "text": "text",
    "enum": "a fixed set of values",
    "uuid": "a UUID",
    "date": "a date",
    "timestamp": "a timestamp",
}

_NEEDS: dict[SlotKind, str] = {
    "temporal": "a date or timestamp column",
    "quantitative": "a numeric column",
    "nominal": "a text or category column",
    "ordinal": "a column with an order, such as a whole number",
    "id": "an id column: text, a UUID or a whole number",
}


def fit(slot: Slot, type_: str) -> float:
    """How well a column's type suits a slot. Zero means it can't fill it."""
    kind = family(type_)
    if kind is None:
        return 0.0
    if slot.with_time and kind != "timestamp":
        return 0.0
    return _FIT[slot.kind].get(kind, 0.0)


def needs(slot: Slot) -> str:
    return "a timestamp column, with a time of day" if slot.with_time else _NEEDS[slot.kind]


_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SPLIT = re.compile(r"[^A-Za-z0-9]+")


def tokens(name: str) -> tuple[str, ...]:
    """A column name as lower-case words: `txnAmount_USD` gives txn, amount, usd."""
    spaced = _CAMEL.sub(" ", name)
    return tuple(t.lower() for t in _SPLIT.split(spaced) if t)


def _name_score(slot: Slot, column: tuple[str, ...]) -> float:
    """Points for a column's name: 4 for a whole-name hit, about 3 for a hit on part of it."""
    best = 0.0
    for rank, wanted in enumerate(slot.names):
        want = tokens(wanted)
        if not want:
            continue
        if want == column:
            score = 4.0
        elif any(column[i : i + len(want)] == want for i in range(len(column) - len(want) + 1)):
            score = 3.0
        else:
            continue
        best = max(best, score - rank * 0.01)
    return best


def _score(slot: Slot, column: Column, stats: ColumnStats | None) -> tuple[float, bool, bool]:
    """A column's score for a slot, whether its name helped, and whether stats did.

    The type gives up to 2 points and the name up to 4. A slot with no names
    to look for takes any column of its kind, so it gets 1 point in place of
    the name's. An id slot wants evidence: a whole number only counts in full
    when its name says id.
    """
    base = fit(slot, column.type)
    if base <= 0:
        return 0.0, False, False
    words = tokens(column.name)
    named = _name_score(slot, words)
    id_like = bool(words) and words[-1] in _ID_WORDS
    evidence = named > 0 or id_like
    whole_number = family(column.type) == "integer"
    if slot.kind == "id" and whole_number and not evidence:
        base = 1.0
    score = base + (named if slot.names else 1.0)
    if slot.kind == "id" and id_like:
        score += 1.0
    if slot.kind in ("quantitative", "nominal", "ordinal") and id_like and named == 0:
        score -= 1.5
    used_stats = False
    distinct = stats.distinct if stats is not None else None
    if distinct is not None:
        if slot.kind == "id":
            if distinct <= 20:
                score -= 1.0
                used_stats = True
            elif evidence or not whole_number:
                score += 1.0
                used_stats = True
        elif slot.kind == "nominal":
            score += 1.0 if distinct <= 30 else (-2.0 if distinct > 200 else 0.0)
            used_stats = distinct <= 30 or distinct > 200
        elif slot.kind == "ordinal" and distinct <= 60:
            score += 0.5
            used_stats = True
    return score, named > 0, used_stats


@dataclass(frozen=True)
class Fit:
    """A template against one set of columns."""

    mapping: dict[str, str | None]
    guesses: list[SlotGuess]
    missing: list[str]
    score: float

    def candidates(self, slot: str) -> list[str]:
        for guess in self.guesses:
            if guess.slot == slot:
                return guess.candidates
        return []

    @property
    def fits(self) -> bool:
        return not self.missing


def _reason(
    slot: Slot, column: Column, named: bool, stats: ColumnStats | None, used_stats: bool
) -> str:
    kind = family(column.type)
    parts = [_FAMILY_WORDS[kind] if kind is not None else column.type.lower()]
    if named:
        parts.append(slot.hint or "its name fits")
    if used_stats and stats is not None and stats.distinct is not None:
        parts.append(f"{stats.distinct:,} distinct values")
    return f"{slot.title}: `{column.name}`, {', '.join(parts)}"


def match(
    template: ChartTemplate,
    columns: Sequence[Column],
    stats: Mapping[str, ColumnStats] | None = None,
) -> Fit:
    """The best column for each slot, each column used once.

    The best-scoring pairs are taken first. If that leaves a required slot
    empty while another choice would fill it, columns are passed along until
    it is filled. An optional slot stays empty unless a column's name fits it.
    """
    stats = stats or {}
    scores: dict[tuple[int, int], tuple[float, bool, bool]] = {}
    could: dict[int, list[tuple[float, int]]] = {}
    for s, slot in enumerate(template.slots):
        for c, column in enumerate(columns):
            if fit(slot, column.type) <= 0:
                continue
            scored = _score(slot, column, stats.get(column.name))
            could.setdefault(s, []).append((-scored[0], c))
            # An optional slot is only guessed when the column's name asks for it:
            # a wrong column there changes the chart without anyone picking it.
            if slot.required or scored[1]:
                scores[(s, c)] = scored
    slot_of: dict[int, int] = {}
    column_of: dict[int, int] = {}
    # Required slots win ties, then the earlier slot, then the earlier column.
    ranked = sorted(
        scores,
        key=lambda p: (-scores[p][0], not template.slots[p[0]].required, p[0], p[1]),
    )
    for s, c in ranked:
        if s not in column_of and c not in slot_of:
            column_of[s], slot_of[c] = c, s

    def place(s: int, seen: set[int]) -> bool:
        options = sorted((c for (slot, c) in scores if slot == s), key=lambda c: -scores[(s, c)][0])
        for c in options:
            if c in seen:
                continue
            seen.add(c)
            holder = slot_of.get(c)
            if holder is None or place(holder, seen):
                column_of[s], slot_of[c] = c, s
                return True
        return False

    for s, slot in enumerate(template.slots):
        if slot.required and s not in column_of and not place(s, set()):
            # Nothing can be passed along, so an optional slot gives its column up.
            for c, holder in list(slot_of.items()):
                if not template.slots[holder].required and (s, c) in scores:
                    del column_of[holder]
                    column_of[s], slot_of[c] = c, s
                    break

    mapping: dict[str, str | None] = {}
    guesses: list[SlotGuess] = []
    missing: list[str] = []
    required_scores: list[float] = []
    extras = 0
    for s, slot in enumerate(template.slots):
        c = column_of.get(s)
        candidates = [columns[i].name for _, i in sorted(could.get(s, []))]
        if c is None:
            mapping[slot.name] = None
            if slot.required:
                missing.append(slot.name)
                reason = f"{slot.title}: needs {needs(slot)}, and there isn't one free"
            else:
                reason = f"{slot.title}: left empty"
            guesses.append(
                SlotGuess(slot=slot.name, column=None, reason=reason, candidates=candidates)
            )
            continue
        column = columns[c]
        score, named, used_stats = scores[(s, c)]
        mapping[slot.name] = column.name
        if slot.required:
            required_scores.append(score)
        else:
            extras += 1
        guesses.append(
            SlotGuess(
                slot=slot.name,
                column=column.name,
                reason=_reason(slot, column, named, stats.get(column.name), used_stats),
                candidates=candidates,
            )
        )
    required = sum(1 for slot in template.slots if slot.required)
    average = sum(required_scores) / required if required else 2.0
    return Fit(
        mapping=mapping,
        guesses=guesses,
        missing=missing,
        score=round(average + 0.1 * extras, 3) if not missing else 0.0,
    )


def resolve_mapping(
    template: ChartTemplate,
    columns: Sequence[Column],
    given: Mapping[str, str | None],
    stats: Mapping[str, ColumnStats] | None = None,
) -> dict[str, str | None]:
    """The column for every slot: the given ones checked, the rest guessed.

    A given column is taken out of the guessing, so two slots don't land on it.
    """
    by_name = {c.name: c for c in columns}
    for name, column in given.items():
        slot = template.slot(name)
        if slot is None:
            known = ", ".join(s.name for s in template.slots)
            raise StelleError(
                "chart_template_mismatch",
                f"{template.name} has no slot called {name}. Its slots: {known}.",
            )
        if column is None:
            if slot.required:
                raise StelleError(
                    "chart_template_mismatch",
                    f"{template.name} needs a column for {slot.name}: {needs(slot)}.",
                )
            continue
        found = by_name.get(column)
        if found is None:
            raise StelleError(
                "chart_template_mismatch",
                f"The cell has no column called {column}. It has: {', '.join(by_name) or 'none'}.",
            )
        if fit(slot, found.type) <= 0:
            raise StelleError(
                "chart_template_mismatch",
                f"{column} is {found.type.lower()}, and {slot.name} needs {needs(slot)}. "
                "Pick another column.",
            )
    taken = {column for column in given.values() if column is not None}
    open_slots = [s for s in template.slots if s.name not in given]
    rest = template.model_copy(update={"slots": open_slots})
    free = [c for c in columns if c.name not in taken]
    guessed = match(rest, free, stats) if open_slots else None
    mapping: dict[str, str | None] = {}
    for slot in template.slots:
        if slot.name in given:
            mapping[slot.name] = given[slot.name]
        else:
            assert guessed is not None
            mapping[slot.name] = guessed.mapping[slot.name]
    empty = [s for s in template.slots if s.required and mapping[s.name] is None]
    if empty:
        slot = empty[0]
        raise StelleError(
            "chart_template_mismatch",
            f"{template.name} doesn't fit this cell: {slot.name} needs {needs(slot)}, "
            "and there isn't one free. Pick another template, or add the column to the cell.",
        )
    return mapping
