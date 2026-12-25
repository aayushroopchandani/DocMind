"""Write the sentence above a finished table: "South has the highest total sales: 140."

Normal code writes it from the full result, not an AI. So the numbers always match the
table, it costs nothing, and names and amounts never leave the backend. The page can't
write it, because it only gets the first 20 rows. This is P21 in docs/known-problems.md.

A wrong sentence is worse than none. So it only says what the numbers show, and it only
names a row if the name is clear.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

import polars as pl

from scripts.data_analysis_agent.analysis.services.profiling.inference import MONTH_NAME
from ...models.plans import PlanColumn, PlanDataType, TopRowsStep
from ..contracts import NativeRecipe, StepMetrics
from .table_facts import (
    MAX_LABEL_LENGTH,
    TEMPORAL_TYPES,
    TableFacts,
    clean_label,
    clear_columns,
    find_facts,
)


# A value keeps the data type of its column, so the page writes it like the table does.
# Words have none.
Part = tuple[Any, PlanDataType | None]

# While a sentence is made, words are plain text, and a list can hold other lists.
_Phrase = str | Part | list[Any]

_MAX_NAMES = 3
_MAX_NAME_LENGTH = 60


def write_sentence(
    *,
    frame: pl.DataFrame,
    columns: tuple[PlanColumn, ...],
    recipe: NativeRecipe,
    step_metrics: tuple[StepMetrics, ...],
) -> tuple[Part, ...]:
    """Return the sentence in parts, or nothing if there is nothing useful to say."""

    if frame.is_empty():
        return ()
    facts = find_facts(
        frame=frame,
        columns=columns,
        recipe=recipe,
        step_metrics=step_metrics,
    )
    return _finish(
        _about_the_numbers(frame, facts)
        or _about_the_cell(frame, columns)
        or _about_the_rows(frame, facts)
    )


# ------------------------------------------------------------------------ the sentences


def _about_the_numbers(frame: pl.DataFrame, facts: TableFacts) -> _Phrase:
    """Return "South has the highest total sales: 140"."""

    if not facts.numbers:
        return ""
    ranking, rows = facts.ranking, frame.height
    compared_rows = ranking.count.input_rows if ranking else rows
    if compared_rows == 1 or (rows == 1 and facts.is_cut):
        return _about_one_row(frame, facts)

    number = facts.numbers[0]
    label = _number_label(number)
    # "Lowest price" for each product: then the lowest one of all is interesting too.
    highest = (
        ranking.is_highest_first if ranking else _first_word(label) not in _LOWEST
    )
    values = frame[number.key]
    if values.dtype.is_float():
        # Two numbers that look the same in the table are equal.
        values = values.round(2 if number.data_type is PlanDataType.CURRENCY else 6)
    best = values.max() if highest else values.min()
    if best is None:
        return ""
    winners = frame.filter(values == best)
    value = (winners[number.key][0], number.data_type)

    if winners.height == rows == compared_rows:
        everyone = "both rows" if rows == 2 else ["all ", _count(rows), " rows"]
        return [
            _listed(_names(facts, winners)) or everyone,
            f" have the {_with_word('same', number)}: ",
            value,
        ]
    is_ranking = (
        ranking is not None
        and isinstance(ranking.step, TopRowsStep)
        and ranking.step.limit > 1
        and not ranking.step.group_by
        and not facts.is_cut
    )
    if is_ranking and winners.height < rows:
        # Best first, also if the plan sorted the table by something else.
        frame = frame.sort(number.key, descending=highest, maintain_order=True)
        if names := _names(facts, frame):
            items = [
                [name, " (", (item, number.data_type), ")"]
                for name, item in zip(names, frame[number.key], strict=True)
            ]
            word = "top" if highest else "lowest"
            if number.data_type in TEMPORAL_TYPES:
                word = _best_word(number, highest)
            return [f"the {word} ", _count(rows), f" by {label}: ", _listed(items)]

    best_label = _with_word(_best_word(number, highest), number)
    if ranking is not None and ranking.count.tied_winners:
        # The table doesn't have every winner, so naming one of them would be unfair.
        return "" if facts.is_cut else [best_label, ": ", value]
    if names := _names(facts, winners):
        verb = "have" if len(names) > 1 or _is_plural(names[0]) else "has"
        each = len(names) > 1 and number.data_type not in TEMPORAL_TYPES
        return [
            ["of these ", _count(rows), " rows, "] if facts.is_cut else "",
            _listed(names),
            f" {verb} the {best_label}: ",
            value,
            " each" if each else "",
        ]
    return [
        best_label,
        [" in these ", _count(rows), " rows"] if facts.is_cut else "",
        ": ",
        value,
        [", in ", _count(winners.height), " rows"] if winners.height > 1 else "",
    ]


def _about_one_row(frame: pl.DataFrame, facts: TableFacts) -> _Phrase:
    """Return "Total sales for South: 140", which doesn't compare it with anything."""

    row = frame.row(0, named=True)
    numbers = [
        (_number_label(column), (row[column.key], column.data_type))
        for column in facts.numbers
        if row[column.key] is not None
    ]
    if not numbers:
        return ""
    name = _listed(_names(facts, frame))
    if len(numbers) == 1:
        ((label, value),) = numbers
        return [label, [" for ", name] if name else "", ": ", value]
    listed = _listed([[f"{label}: ", value] for label, value in numbers])
    return ["for ", name, ", ", listed] if name else listed


def _about_the_cell(frame: pl.DataFrame, columns: tuple[PlanColumn, ...]) -> _Phrase:
    """Return "Region: South" for a table with only one cell."""

    if frame.shape != (1, 1) or not (clear := clear_columns(columns)):
        return ""
    ((key, column),) = clear.items()
    value = frame[key][0]
    if value is None or not 0 < len(str(value).strip()) <= _MAX_NAME_LENGTH:
        return ""
    return [_number_label(column), ": ", (value, column.data_type)]


def _about_the_rows(frame: pl.DataFrame, facts: TableFacts) -> _Phrase:
    """Return how many rows a list has, or how many of them match."""

    rows, all_rows = frame.height, facts.filtered_from
    if all_rows is not None and rows < all_rows:
        match = "matches" if rows == 1 else "match"
        return [_count(rows), " of ", _count(all_rows), f" rows {match} this question"]
    if rows == 1:
        return ""
    if all_rows is not None:
        return ["all ", _count(rows), " rows match this question"]
    return ["the table has ", _count(rows), " rows"]


# ------------------------------------------------------------------------ names of rows


def _names(facts: TableFacts, rows: pl.DataFrame) -> list[_Phrase]:
    """Return a name for each row, or nothing if one of them has no clear name."""

    if not facts.names or rows.height > _MAX_NAMES:
        return []
    names = [_name(facts, row) for row in rows.iter_rows(named=True)]
    return names if all(names) else []


def _name(facts: TableFacts, row: Mapping[str, Any]) -> _Phrase:
    parts: list[_Phrase] = []
    for column in facts.names:
        value, label = row[column.key], _label(column)
        if value is None or value == "":
            part = f"{_ROWS}with no {label}"
        elif isinstance(value, bool):
            part = [f"{_ROWS}where {label} is ", (value, column.data_type)]
        elif 0 < len(text := str(value).strip()) <= _MAX_NAME_LENGTH:
            part = (value, column.data_type)
            if column.data_type is PlanDataType.DATE:
                in_label = _SPAN.fullmatch(label)
                span = facts.spans.get(column.key) or (in_label and in_label[1])
                part = [f"the {span.lower()} of ", part] if span else part
            elif not _is_clear_alone(column, text):
                # A note stays at the end: "Weekday 1 (1 = Monday)".
                label, note = _LABEL_AND_NOTE.fullmatch(label).groups(default="")
                part = [f"{label} ", part, note and f" {note}"]
        else:
            return ""
        parts.append(part)
    if len(parts) > 1 and any(_is_plural(part) for part in parts):
        return ""
    return parts if len(parts) == 1 else [parts[0], " / ", parts[1]]


def _is_clear_alone(column: PlanColumn, text: str) -> bool:
    """Return whether a name needs no label. "102" does: "Room 102"."""

    if column.data_type is PlanDataType.PERIOD:
        return not text.isdigit()
    return column.data_type is PlanDataType.STRING and text[0].isalpha()


def _is_plural(name: _Phrase) -> bool:
    """Return whether it says "rows with no region" and not a name."""

    while isinstance(name, list):
        name = name[0]
    return isinstance(name, str) and name.startswith(_ROWS)


# -------------------------------------------------------------------------------- words


_ROWS = "rows "

# Written small in a sentence, if a label has no other words with a capital letter. A
# word that isn't here can be a name, such as "Paris", or another language: "Umsatz".
_ORDINARY_WORDS = frozenset(
    """
    adjusted after age amount amounts and annual average balance before biggest budget
    by calculated category change city commission cost costs count country customer
    customers daily date day days deductions delivery department difference discount
    discounted discounts earnings employee employees estimated expected expense expenses
    fee fees final for from grade gross growth highest hours in income invoice invoices
    item items largest left lowest margin max maximum mean median min minimum minus
    month monthly net not number of open order orders paid payment payments pending per
    percentage points price prices product products profit profits quantity quarter rate
    rating ratio refunds region remaining rent returns revenue room row rows salary sale
    sales savings score share shipping size smallest sold spend spending spent staff
    stock store stores sum target tax taxes team the time to total totals unit units
    unpaid value values visitors visits wages week weekday weekly weight with without
    year yearly
    """.split()
)
_WORD = re.compile(r"[^\W\d_]+")
# A label can say it already: "Largest order", "Min. sales".
_HIGHEST = {
    "highest": "highest",
    "largest": "largest",
    "biggest": "biggest",
    "maximum": "highest",
    "max": "highest",
}
_LOWEST = {
    "lowest": "lowest",
    "smallest": "smallest",
    "minimum": "lowest",
    "min": "lowest",
}
_COMPARES = re.compile(
    r"\b(highest|max(imum)?|lowest|min(imum)?|largest|biggest|smallest|cheapest|best"
    r"|worst|top|latest|earliest|first|last)\b",
    re.IGNORECASE,
)
# "Month", "Sales month" or "Week starting": then a date stands for all of its days.
_SPAN = re.compile(
    r"(?:\w+ )?(week|month|quarter|year)(?: \w+){0,2}",
    re.IGNORECASE,
)
# Also one that is only a number or a time: "2024", "Jan 2025", "Q1", "Column 2".
_ODD_LABEL = re.compile(
    rf'[?!:;"]|^\d|^{MONTH_NAME}[\W\d]*$'
    r"|^([a-z]{1,2}|column|week|month|quarter|year)\W*\d[\W\d]*$",
    re.IGNORECASE,
)
_LABEL_AND_NOTE = re.compile(r"(.*?\S)\s*(\([^()]*\))?")


def _count(rows: int) -> Part:
    return rows, PlanDataType.INTEGER


def _label(column: PlanColumn) -> str:
    """Return a column's name for the middle of a sentence, such as "total sales".

    With a word that nobody knows, the whole label stays as it is in the table: "Sales
    in Paris". Half of it would look odd: "sales in Paris", but "sales After Rent".
    """

    label = clean_label(column.label)
    if _ODD_LABEL.search(label) or len(label) > MAX_LABEL_LENGTH // 2:
        return f'"{label}"'
    # "VAT" and "iPhone" stay as they are in any case.
    capitals = {word for word in _WORD.findall(label) if word.istitle()}
    if any(word.lower() not in _ORDINARY_WORDS for word in capitals):
        return label
    return _WORD.sub(
        lambda word: word[0].lower() if word[0] in capitals else word[0],
        label,
    )


def column_name(column: PlanColumn) -> str:
    """Return a column's name for other texts about the result, such as a chart's."""

    return _label(column)


def _first_word(label: str) -> str:
    return label.partition(" ")[0].rstrip(".").lower()


def _number_label(column: PlanColumn, label: str = "") -> str:
    """Return the label with its unit, as in the heading: "total sales (USD)"."""

    label, unit = label or _label(column), column.unit
    # A percentage has a % sign.
    if not unit or column.data_type is PlanDataType.PERCENTAGE:
        return label
    if re.search(rf"(?<!\w){re.escape(unit)}(?!\w)", label, re.IGNORECASE):
        return label
    return f"{label} ({unit})"


def _best_word(column: PlanColumn, highest: bool) -> str:
    if column.data_type in TEMPORAL_TYPES:
        return "latest" if highest else "earliest"
    return "highest" if highest else "lowest"


def _with_word(word: str, column: PlanColumn) -> str:
    """Return "highest total sales", but never "highest lowest price"."""

    label = _label(column)
    said = {"highest": _HIGHEST, "lowest": _LOWEST}.get(word, {})
    rest = label.partition(" ")[2]
    if rest and _first_word(label) in said:
        word, label = said[_first_word(label)], rest
    if label.startswith('"') or (word != "same" and _COMPARES.search(label)):
        word, label = f"{word} value for", f'"{clean_label(column.label)}"'
    return f"{word} {_number_label(column, label)}"


def _listed(items: Sequence[_Phrase]) -> list[_Phrase]:
    """Return "A, B and C"."""

    return [
        part
        for index, item in enumerate(items)
        for part in (
            "" if not index else " and " if index == len(items) - 1 else ", ",
            item,
        )
    ]


def _finish(phrase: _Phrase) -> tuple[Part, ...]:
    """Join the words, and add the capital letter and the full stop."""

    parts: list[Part] = []
    waiting = [phrase]
    while waiting:
        item = waiting.pop()
        if isinstance(item, list):
            waiting += reversed(item)
        elif isinstance(item, tuple):
            parts.append(item)
        elif item and parts and parts[-1][1] is None:
            parts[-1] = (parts[-1][0] + item, None)
        elif item:
            parts.append((item, None))
    if not parts:
        return ()
    words, data_type = parts[0]
    # A value stays as it is in the sheet, and so does a name such as "iPhone sales".
    if data_type is None and words.split()[0].islower():
        parts[0] = (words[0].upper() + words[1:], None)
    if not str(parts[-1][0]).endswith((".", "!", "?")):
        parts.append((".", None))
    return tuple(parts)


__all__ = ["Part", "column_name", "write_sentence"]
