"""All rows of a result, for the page and for a file (P23 in docs/known-problems.md).

The sample above a result stops at 20 rows. This reads the stored result itself: some
rows at a time for the table that the user opens, and the whole table as an Excel or a
CSV file.

Like the sample, it goes to the page of the user who asked, and nowhere else. So it
shows their own order numbers and phone numbers. A new reader that sends it to an AI or
writes it to a log has to pass it through the privacy gateway first.

The stored file itself is never handed out. Its first row holds keys such as "c_0001",
an empty cell is written as "\\N", and a month of a sheet without years as "month-02".
"""

from __future__ import annotations

import csv
import io
import math
import re
from collections.abc import Iterable, Iterator, Sequence
from contextlib import suppress
from datetime import date, datetime
from itertools import islice
from typing import Any, Literal

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from ....runtime.models.plans import PlanColumn, PlanDataType
from ...formulas.safety import as_shown_text
from .previews import MAX_PREVIEW_TEXT, shown_value


# The page asks for the next rows when the user wants more of them.
MAX_PAGE_ROWS = 200
# A wide result gets fewer rows at a time, so that one reply stays small.
MAX_PAGE_CELLS = 20_000

# What one sheet of an Excel file can hold. One of its rows is the header.
MAX_EXCEL_ROWS = 1_048_575
MAX_EXCEL_COLUMNS = 16_384
MAX_EXCEL_TEXT = 32_767
# Writing an Excel file takes about five seconds for a million cells.
MAX_EXCEL_CELLS = 2_000_000

FileKind = Literal["xlsx", "csv"]
CONTENT_TYPES: dict[str, str] = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv; charset=utf-8",
}

_CUT = "…"
_TOO_BIG_FOR_EXCEL = "This result is too big for an Excel file. Download it as CSV."
_MONEY_FORMAT = "#,##0.00"
_DATE_FORMAT = "yyyy-mm-dd"
# A month of a sheet without years is stored as "month-02". The page writes its name.
_MONTH_WITHOUT_A_YEAR = re.compile(r"month-(0[1-9]|1[0-2])")
_MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


class ResultTooBigError(ValueError):
    """The result doesn't fit in the file that was asked for."""


class ResultRowsPage(BaseModel):
    """Some rows of a result, written like its sample.

    `row_count` is the size of the whole result. `next_offset` is where the next rows
    start, or None after the last one.
    """

    row_count: int = Field(ge=0)
    offset: int = Field(ge=0)
    next_offset: int | None = Field(default=None, ge=1)
    columns: tuple[str, ...] = Field(default=(), max_length=500)
    rows: tuple[dict[str, JsonValue], ...] = Field(
        default=(),
        max_length=MAX_PAGE_ROWS,
    )

    model_config = ConfigDict(extra="forbid", frozen=True)


def rows_at_a_time(column_count: int, limit: int = MAX_PAGE_ROWS) -> int:
    """Return how many rows one reply holds for a result this wide."""

    by_width = MAX_PAGE_CELLS // max(1, column_count) or 1
    return max(1, min(limit, MAX_PAGE_ROWS, by_width))


def page_of_rows(
    rows: Iterable[Sequence[Any]],
    columns: Sequence[PlanColumn],
    *,
    row_count: int,
    offset: int = 0,
    limit: int = MAX_PAGE_ROWS,
) -> ResultRowsPage:
    """Return the rows from `offset` on, as many as fit in one reply."""

    limit = rows_at_a_time(len(columns), limit)
    keys = [column.key for column in columns]
    # One more than asked for, to see if the result goes on.
    taken = list(islice(rows, offset, offset + limit + 1))
    more = len(taken) > limit
    shown = taken[:limit]
    return ResultRowsPage(
        row_count=max(row_count, offset + len(taken)),
        offset=offset,
        next_offset=offset + limit if more else None,
        columns=tuple(keys),
        rows=tuple(
            {key: _on_the_page(value) for key, value in zip(keys, row, strict=True)}
            for row in shown
        ),
    )


def _on_the_page(value: Any) -> Any:
    """Return a value as the sample writes it. Cut text ends with "…" here."""

    if isinstance(value, str) and len(value) > MAX_PREVIEW_TEXT:
        return f"{shown_value(value)}{_CUT}"
    return shown_value(value)


def heading(column: PlanColumn) -> str:
    """Return the heading of a column with its unit, as above the table on the page."""

    unit = column.unit
    if column.data_type is PlanDataType.PERCENTAGE:
        # On the page, each cell of the column ends with a % sign. In a file, the
        # cells are plain numbers.
        unit = unit or "%"
    label = column.label
    if not unit or re.search(
        rf"(?<!\w){re.escape(unit)}(?!\w)",
        label,
        re.IGNORECASE,
    ):
        return label
    return f"{label} ({unit})"


def result_file(
    kind: FileKind,
    rows: Iterable[Sequence[Any]],
    columns: Sequence[PlanColumn],
    *,
    row_count: int,
) -> bytes:
    """Return the whole result as a file of this kind."""

    if kind == "csv":
        return csv_file(rows, columns)
    return excel_file(rows, columns, row_count=row_count)


def csv_file(rows: Iterable[Sequence[Any]], columns: Sequence[PlanColumn]) -> bytes:
    """Return the whole result as a CSV file that a spreadsheet opens well.

    It starts with the mark that tells Excel that the text is UTF-8. Without it, "€"
    and "é" come out as other letters.
    """

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([_safe_in_a_sheet(heading(column)) for column in columns])
    for row in rows:
        writer.writerow(
            [
                _in_csv(_in_a_file(value, column))
                for value, column in zip(row, columns, strict=True)
            ]
        )
    return buffer.getvalue().encode("utf-8-sig")


def _in_a_file(value: Any, column: PlanColumn) -> Any:
    """Return a value as a file shows it, where it is stored in a form of its own.

    The page writes "February" for the stored "month-02", and so does a file. A month
    with its year stays "2025-02": that sorts by time in a spreadsheet.
    """

    if column.data_type is PlanDataType.PERIOD and isinstance(value, str):
        found = _MONTH_WITHOUT_A_YEAR.fullmatch(value)
        if found:
            return _MONTH_NAMES[int(found[1]) - 1]
    return value


def _in_csv(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # 15 digits are what a spreadsheet keeps. With more of them, 0.1 + 0.2 reads
        # 0.30000000000000004.
        return format(value, ".15g") if math.isfinite(value) else ""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return _safe_in_a_sheet(str(value))


def _safe_in_a_sheet(text: str) -> str:
    """Return text that a spreadsheet keeps as text when it opens the file.

    A CSV file can't say what is text, so "=1+1" would be calculated, and worse can be
    done that way. A phone number such as "+49 170 1234567" stays as it is.
    """

    return as_shown_text(text)


def excel_file(
    rows: Iterable[Sequence[Any]],
    columns: Sequence[PlanColumn],
    *,
    row_count: int,
) -> bytes:
    """Return the whole result as an Excel file with one sheet, "Result".

    Every cell has the type of its column. Text is stored as text, so "=1+1" is never
    calculated and an order number keeps its zeros: "00123".
    """

    most_rows = min(MAX_EXCEL_ROWS, MAX_EXCEL_CELLS // max(1, len(columns)))
    if row_count > most_rows or len(columns) > MAX_EXCEL_COLUMNS:
        raise ResultTooBigError(_TOO_BIG_FOR_EXCEL)
    workbook = Workbook(write_only=True)
    try:
        sheet = workbook.create_sheet("Result")
        sheet.freeze_panes = "A2"
        bold = Font(bold=True)
        names = [heading(column) for column in columns]
        for number, name in enumerate(names, start=1):
            width = min(max(len(name) + 2, 12), 40)
            sheet.column_dimensions[get_column_letter(number)].width = width
        header = []
        for name in names:
            cell = _text_cell(sheet, name)
            cell.font = bold
            header.append(cell)
        sheet.append(header)
        for row in _at_most(rows, most_rows):
            sheet.append(
                [
                    _excel_cell(sheet, _in_a_file(value, column), column)
                    for value, column in zip(row, columns, strict=True)
                ]
            )
        buffer = io.BytesIO()
        workbook.save(buffer)
    except BaseException:
        # openpyxl writes the rows to a temporary file, and only removes it when the
        # workbook is saved. So a half-written one is saved to nowhere.
        with suppress(Exception):
            workbook.save(io.BytesIO())
        raise
    finally:
        workbook.close()
    return buffer.getvalue()


def _at_most(rows: Iterable[Sequence[Any]], limit: int) -> Iterator[Sequence[Any]]:
    """Yield the rows, and stop a result that has more of them than it said."""

    for number, row in enumerate(rows):
        if number >= limit:
            raise ResultTooBigError(_TOO_BIG_FOR_EXCEL)
        yield row


def _text_cell(sheet: Any, text: str) -> WriteOnlyCell:
    # Excel can't store some control characters, and no more than 32,767 letters.
    cell = WriteOnlyCell(sheet, value=ILLEGAL_CHARACTERS_RE.sub("", text)[:MAX_EXCEL_TEXT])
    # Set after the value: a text that starts with "=" would be stored as a formula.
    cell.data_type = "s"
    return cell


def _excel_cell(sheet: Any, value: Any, column: PlanColumn) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        if column.data_type is not PlanDataType.CURRENCY:
            return value
        cell = WriteOnlyCell(sheet, value=value)
        cell.number_format = _MONEY_FORMAT
        return cell
    if isinstance(value, (date, datetime)):
        cell = WriteOnlyCell(sheet, value=value)
        cell.number_format = _DATE_FORMAT
        return cell
    return _text_cell(sheet, str(value))


__all__ = [
    "CONTENT_TYPES",
    "FileKind",
    "MAX_EXCEL_CELLS",
    "MAX_EXCEL_ROWS",
    "MAX_PAGE_CELLS",
    "MAX_PAGE_ROWS",
    "ResultRowsPage",
    "ResultTooBigError",
    "csv_file",
    "excel_file",
    "heading",
    "page_of_rows",
    "result_file",
    "rows_at_a_time",
]
