"""Read the numbers in a sheet, a whole column at a time.

One cell alone doesn't tell that 1.200 means 1200, and a cell that shows €200 holds just
200. The agent used to add it to the $100 above. These are P35 and P36 in
docs/known-problems.md.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping
from decimal import Decimal
from functools import lru_cache

from scripts.data_analysis_agent.analysis.services.profiling.inference import (
    detect_unit,
)
from scripts.data_analysis_agent.analysis.services.units import unit_signature
from scripts.data_analysis_agent.written_numbers import (
    CURRENCIES,
    DecimalMarks,
    is_unclear,
    parse_written_number,
    read_number,
    two_readings,
    unit_next_to_number,
    with_decimal_point,
)

from ..models import UnclearNumber, WorkbookCellType, WorkbookRangeSnapshot
from ..models.workbook import a1_bounds, column_label


# In a format, [$€-407] shows a €, and [$-409] shows nothing.
_SYMBOL = re.compile(r"\[\$([^\]-]*)[^\]]*\]")
# Text that a format only shows, such as the € in "€"#,##0.
_JUST_SHOWN = re.compile(r'"[^"]*"|\\.')
_SIGNS = {"USD": "$", "EUR": "€", "GBP": "£", "INR": "₹"}


def with_clear_numbers(
    snapshot: WorkbookRangeSnapshot,
) -> tuple[WorkbookRangeSnapshot, UnclearNumber | None]:
    """Return the table with numbers that can only mean one thing.

    The text "1.200" becomes "1200" if the other numbers have a decimal comma. Where a
    column has several currencies, the 200 that shows as €200 becomes "€200". A number
    that stays unclear is returned as well, so that the user can hear about it.
    """

    rows = [
        row for row in range(snapshot.row_count) if row != snapshot.header_row_index
    ]
    columns = {
        column: {
            row: value
            for row in rows
            if isinstance(value := snapshot.values[row][column], str) and value.strip()
        }
        for column in range(snapshot.column_count)
    }
    marks = DecimalMarks(columns)
    changes: dict[tuple[int, int], str] = {}
    unclear: UnclearNumber | None = None
    for column, texts in columns.items():
        numbers = {
            row: value
            for row in rows
            if isinstance(value := snapshot.values[row][column], (int, float))
            and not isinstance(value, bool)
        }
        clear, first_unclear = _clear_texts(column, texts, numbers.values(), marks)
        if first_unclear is not None and unclear is None:
            read_as, other = two_readings(
                texts[first_unclear],
                comma=first_unclear in clear,
            )
            unclear = UnclearNumber(
                written=texts[first_unclear].strip()[:60],
                cell=_cell(snapshot, first_unclear, column),
                read_as=read_as,
                other=other,
            )
        clear |= _with_units(snapshot, column, numbers, texts.values())
        changes |= {(row, column): text for row, text in clear.items()}
    if not changes:
        return snapshot, unclear
    return _with_changes(snapshot, changes), unclear


def _clear_texts(
    column: int,
    texts: Mapping[int, str],
    numbers: Collection[float],
    marks: DecimalMarks,
) -> tuple[dict[int, str], int | None]:
    """Rewrite numbers such as 1.200, and return the first row that stays unclear."""

    doubtful = {row: text for row, text in texts.items() if is_unclear(text)}
    if not doubtful:
        return {}, None
    amounts = sum(read_number(text) is not None for text in texts.values())
    if amounts + len(numbers) < len(texts) - amounts:
        # Mostly words, so 1.200 can be a version or a chapter.
        return {}, None
    mark = marks.of(column)
    if mark == ",":
        return {row: with_decimal_point(text) for row, text in doubtful.items()}, None
    # 1,200 is a common way to write 1200, but 1.200 can be both.
    unclear = {row: text for row, text in doubtful.items() if "." in text}
    if mark == "." or not unclear:
        return {}, None
    # Next to 950, 1.200 is probably more than a thousand, because 1.2 needs no zeros.
    # And prices have no three decimals.
    next_to_whole_number = any(number % 1 == 0 for number in numbers) or any(
        text.strip().isdigit() for text in texts.values()
    )
    clear = {
        row: with_decimal_point(text)
        for row, text in unclear.items()
        if next_to_whole_number or unit_next_to_number(text) in CURRENCIES
    }
    return clear, next(iter(unclear))


def _with_units(
    snapshot: WorkbookRangeSnapshot,
    column: int,
    numbers: Mapping[int, float],
    texts: Iterable[str],
) -> dict[int, str]:
    """Write numbers with the unit that the sheet shows, if the column needs that.

    It does if it has several units, or if "20%" also stands there as text. A cell that
    shows 20% holds 0.2, but the text counts as 20, and so does a column with a name
    such as "Margin %".
    """

    shown = {
        row: unit
        for row in numbers
        if (number_format := snapshot.number_formats[row][column]) is not None
        and (unit := _unit_shown(number_format)) is not None
    }
    if not shown:
        return {}
    expected = {
        number.unit
        for text in texts
        if (number := parse_written_number(text)) is not None and number.unit
    }
    if snapshot.header_row_index is not None:
        name = detect_unit(snapshot.values[snapshot.header_row_index][column])
        expected |= {unit_signature(name).family} & {*CURRENCIES, "percent"}
    if len(expected | set(shown.values())) < 2 and "percent" not in expected:
        return {}
    return {
        row: _as_shown(
            numbers[row],
            unit,
            number_format=snapshot.number_formats[row][column] or "",
        )
        for row, unit in shown.items()
    }


def _with_changes(
    snapshot: WorkbookRangeSnapshot,
    changes: Mapping[tuple[int, int], str],
) -> WorkbookRangeSnapshot:
    return snapshot.model_copy(
        update={
            "values": tuple(
                tuple(
                    changes.get((row, column), value)
                    for column, value in enumerate(values)
                )
                for row, values in enumerate(snapshot.values)
            ),
            "cell_types": tuple(
                tuple(
                    WorkbookCellType.STRING if (row, column) in changes else kind
                    for column, kind in enumerate(kinds)
                )
                for row, kinds in enumerate(snapshot.cell_types)
            ),
        }
    )


@lru_cache(maxsize=512)
def _unit_shown(number_format: str) -> str | None:
    """Return what a format shows next to a number, such as "EUR" for #,##0 [$€-407]."""

    return unit_next_to_number(_SYMBOL.sub(r"\1", number_format).split(";")[0])


def _as_shown(value: float, unit: str, *, number_format: str) -> str:
    """Write 200 as €200, and 0.2 as 20%."""

    number = Decimal(str(value))
    if unit == "percent":
        if "%" in _JUST_SHOWN.sub("", number_format):
            number *= 100
        return f"{number.normalize():f}%"
    sign = "-" if number < 0 else ""
    return f"{sign}{_SIGNS[unit]}{abs(number):,f}"


def _cell(snapshot: WorkbookRangeSnapshot, row: int, column: int) -> str:
    top, left, _, _ = a1_bounds(snapshot.range_a1)
    return f"{column_label(left + column)}{top + row}"


__all__ = ["with_clear_numbers"]
