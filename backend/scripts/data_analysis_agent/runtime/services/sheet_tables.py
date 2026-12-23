"""Decide which rows of a sheet belong to a table, and which only add it up.

Both change every total, and the answer itself doesn't show it. These are P33 and P34 in
docs/known-problems.md.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from math import isclose

from scripts.data_analysis_agent.analysis.services.profiling.inference import (
    parse_number,
    parse_period,
)

from ..models import WorkbookCellType, WorkbookRangeSnapshot
from ..models.workbook import a1_bounds, column_label
from .sheet_dates import cell_kind, is_date_text


# Nobody calls a region or a product just "Total".
_JUST_TOTAL = re.compile(
    r"\W*(?:(?:grand|overall|net|sub)[\s-]*)?(?:totals?|sum)\W*", re.IGNORECASE
)
_TOTAL_WORD = re.compile(r"\b(?:sub[\s-]*)?totals?\b|^sum\b", re.IGNORECASE)
# Such as =SUM(B2:B9). Not =SUM(Jan!B2:B9), which reads another sheet, and not
# =MAX(A$2:A9)+1, which numbers the rows.
_COLUMN_FORMULA = re.compile(
    r"\b(?:SUM|SUBTOTAL|AGGREGATE|AVERAGE|MEDIAN|MIN|MAX|COUNTA?)\s*\("
    r"[^()!]*?\$?([A-Z]{1,3})\$?(\d+)\s*:\s*\$?([A-Z]{1,3})\$?(\d+)"
    r"[^()]*\)(?!\s*\+\s*\d)",
    re.IGNORECASE,
)


def total_rows(
    snapshot: WorkbookRangeSnapshot,
    rows: Sequence[int],
    *,
    column_names: Sequence[str],
    question: str,
) -> frozenset[int]:
    """Return the rows that repeat what other rows add up to, such as "Total".

    The word isn't enough, because "Total Care" can be a product. The row also has to
    match the sum of the rows above, or be the only "Total" and the last row.
    """

    filled = [row for row in rows if _texts(snapshot, row) or _numbers(snapshot, row)]
    if len(filled) < 2:
        return frozenset()
    totals: list[int] = []
    everything = [0.0] * snapshot.column_count
    since_last_total = [0.0] * snapshot.column_count
    for row in filled:
        numbers = _numbers(snapshot, row)
        names = [
            text
            for text in _texts(snapshot, row).values()
            if parse_number(text) is None
        ]
        sums = (everything, since_last_total)
        if any(map(_TOTAL_WORD.search, names)):
            is_total = _largest_is_a_sum(numbers, *sums)
        else:
            # A last row without a name or a date, where every number is a sum.
            is_total = (
                not names
                and not _has_date(snapshot, row)
                and row == filled[-1]
                and len(filled) - len(totals) > 2
                and all(
                    _largest_is_a_sum({column: number}, *sums)
                    for column, number in numbers.items()
                )
            )
        if is_total or _sums_up_its_column(snapshot, row, filled):
            totals.append(row)
            since_last_total = [0.0] * snapshot.column_count
            continue
        for column, number in numbers.items():
            everything[column] += number
            since_last_total[column] += number
    if len(totals) > len(filled) - len(totals) + 1:
        # More totals than rows to add up, so these formulas do something else.
        return frozenset()

    # Someone may have typed the total by hand and changed a sale later.
    named_total = [
        row
        for row in filled
        if row not in totals
        and _JUST_TOTAL.fullmatch(next(iter(_texts(snapshot, row).values()), ""))
    ]
    if named_total == filled[-1:]:
        totals += named_total

    # A total of everything isn't needed, because the other rows give the same number.
    subtotals = [
        row
        for row in totals
        if not _largest_is_a_sum(_numbers(snapshot, row), everything)
    ]
    if _is_asked_for(
        subtotals,
        snapshot,
        known=[
            *column_names,
            *(
                text
                for row in filled
                if row not in totals
                for text in _texts(snapshot, row).values()
            ),
        ],
        question=question,
    ):
        return frozenset()
    return frozenset(totals)


def goes_on_below(
    table: WorkbookRangeSnapshot,
    part: WorkbookRangeSnapshot,
) -> bool | None:
    """Tell if the rows below an empty row still belong to the table above it.

    Both start in the same column, and the part has no column names. None means that
    the rows fit, but could be something else, such as "Target 500".
    """

    if part.column_count > table.column_count or any(
        map(_TOTAL_WORD.search, _texts(part, 0).values())
    ):
        return False
    above = [_kinds(table, column) for column in range(table.column_count)]
    below = [_kinds(part, column) for column in range(part.column_count)]
    if not any(above):
        # The table has only its names so far, so these are its first rows.
        return True
    pairs = list(zip(above, below))
    if any(kinds and not _same_kinds(kinds, other) for kinds, other in pairs):
        return False
    same_width = part.column_count == table.column_count
    if any("number" in kinds for kinds in above):
        if not any("number" in kinds & other for kinds, other in pairs):
            return False
    elif not same_width:
        return False

    # Notes under a table have names of their own, and are rarely as wide as the table.
    names = [_column_texts(part, column) for column in range(part.column_count)]
    if (
        (same_width and part.column_count > 2)
        or any(
            texts & _column_texts(table, column) for column, texts in enumerate(names)
        )
        # No names at all, or only dates, months and years.
        or all(is_date_text(text) or parse_period(text) for text in set().union(*names))
    ):
        return True
    return None


def _largest_is_a_sum(numbers: dict[int, float], *sums: Sequence[float]) -> bool:
    """Check the largest number, because the others can be an average or a price."""

    if not numbers:
        return False
    column = max(numbers, key=lambda key: abs(numbers[key]))
    # A total that was typed by hand is often rounded.
    return any(
        total[column] != 0 and isclose(numbers[column], total[column], rel_tol=0.001)
        for total in sums
    )


def _sums_up_its_column(
    snapshot: WorkbookRangeSnapshot,
    row: int,
    rows: Sequence[int],
) -> bool:
    """Tell if a formula in this row reads other rows of the table, in its own column."""

    top, left, _, _ = a1_bounds(snapshot.range_a1)
    for column in _numbers(snapshot, row):
        found = _COLUMN_FORMULA.search(snapshot.formulas[row][column] or "")
        if found is None:
            continue
        first_column, first_row, last_column, last_row = found.groups()
        summed = range(int(first_row) - top, int(last_row) - top + 1)
        if first_column.upper() == last_column.upper() == column_label(
            left + column
        ) and any(other in summed for other in rows if other != row):
            return True
    return False


def _is_asked_for(
    subtotals: Sequence[int],
    snapshot: WorkbookRangeSnapshot,
    *,
    known: Sequence[str],
    question: str,
) -> bool:
    """Tell if the question names a subtotal that the other rows can't explain.

    In "What are the total assets?", nothing else in the sheet says which rows are
    assets. In "What are the total North sales?", the rows of North do.
    """

    known_words = set(_plain(" ".join(known)).split())
    for row in subtotals:
        for name in _texts(snapshot, row).values():
            subject = set(_plain(_TOTAL_WORD.sub(" ", name)).split())
            if (
                subject
                and not subject & known_words
                and f" {_plain(name)} " in f" {_plain(question)} "
            ):
                return True
    return False


def _plain(text: str) -> str:
    """Return the words in lower case, without punctuation."""

    return " ".join(re.findall(r"\w+", text.casefold()))


def _texts(snapshot: WorkbookRangeSnapshot, row: int) -> dict[int, str]:
    return {
        column: value.strip()
        for column, value in enumerate(snapshot.values[row])
        if isinstance(value, str) and value.strip()
    }


def _numbers(snapshot: WorkbookRangeSnapshot, row: int) -> dict[int, float]:
    """Return the amounts in a row, also those stored as text, such as "$1,200"."""

    return {
        column: number[0]
        for column, value in enumerate(snapshot.values[row])
        if cell_kind(snapshot, row, column) is not WorkbookCellType.DATE
        and (number := parse_number(value)) is not None
    }


def _has_date(snapshot: WorkbookRangeSnapshot, row: int) -> bool:
    return any(
        cell_kind(snapshot, row, column) is WorkbookCellType.DATE
        for column in range(snapshot.column_count)
    )


def _data_rows(snapshot: WorkbookRangeSnapshot) -> list[int]:
    return [
        row for row in range(snapshot.row_count) if row != snapshot.header_row_index
    ]


def _column_texts(snapshot: WorkbookRangeSnapshot, column: int) -> set[str]:
    return {
        value.strip().casefold()
        for row in _data_rows(snapshot)
        if isinstance(value := snapshot.values[row][column], str) and value.strip()
    }


def _kinds(snapshot: WorkbookRangeSnapshot, column: int) -> set[str]:
    kinds = {
        _kind(snapshot.values[row][column], cell_kind(snapshot, row, column))
        for row in _data_rows(snapshot)
    }
    return {kind for kind in kinds if kind is not None}


def _same_kinds(above: set[str], below: set[str]) -> bool:
    """Tell if a column goes on with values like the ones above.

    A date can be typed as text, and then it fits with other dates and with other text.
    """

    fitting = set(above)
    if above & {"date", "text"}:
        fitting.add("written date")
    if "written date" in above:
        fitting |= {"date", "text"}
    return below <= fitting


def _kind(value: object, cell_type: WorkbookCellType | None) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if cell_type is WorkbookCellType.DATE:
        return "date"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return "written date" if is_date_text(value) else "text"
