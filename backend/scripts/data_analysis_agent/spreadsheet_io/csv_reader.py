"""CSV bytes to the interchange model.

Import has to accept what people actually have, and half of it is CSV. The
conversion is deliberately conservative: values are typed only when the whole
token is unambiguous, because a CSV that turns `007` into `7` or a product
code into a date has destroyed data rather than imported it.

`1.200` is the exception. It means 1200 in half of Europe, so the other numbers in the
file have to tell. If they can't, the best guess comes with a warning. This is P36 in
docs/known-problems.md.
"""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from collections.abc import Mapping
from typing import Final

from openpyxl.utils import get_column_letter

from scripts.data_analysis_agent.spreadsheet_io.limits import (
    DEFAULT_LIMITS,
    SpreadsheetConversionError,
    SpreadsheetLimits,
    ensure,
)
from scripts.data_analysis_agent.spreadsheet_io.workbook_model import (
    Cell,
    CellType,
    ConversionWarning,
    WorkbookDocument,
    Worksheet,
)
from scripts.data_analysis_agent.written_numbers import (
    DecimalMark,
    DecimalMarks,
    is_unclear,
    two_readings,
    with_decimal_point,
)


_SNIFF_BYTES: Final[int] = 16_384
_BOOLEANS: Final[dict[str, bool]] = {"true": True, "false": False}
# Such as 1.300,50 and 1 300,50 and 0,5. Not 1.300,50 €, because a sheet has no place
# for the € and the agent reads it well.
_WITH_DECIMAL_COMMA: Final = re.compile(
    r"-?(?:[1-9]\d{0,2}(?:[.\s]\d{3})+|\d+)(?:,\d+)?"
)


def _decode(content: bytes) -> str:
    """UTF-8 first (with or without BOM), then a permissive fallback."""

    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise SpreadsheetConversionError(
        "undecodable_csv", "This CSV file is not valid UTF-8 or Windows-1252 text."
    )


def _dialect(sample: str) -> type[csv.Dialect] | csv.Dialect:
    """Detect the delimiter; European exports are frequently semicolon-based."""

    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        return csv.excel


def _decimal_commas(
    columns: Mapping[int, Mapping[int, str]],
    *,
    delimiter: str,
) -> tuple[set[int], tuple[int, int] | None]:
    """Return the columns with decimal commas, and a cell that can mean two things."""

    marks = DecimalMarks(columns)
    commas: set[int] = set()
    unclear: tuple[int, int] | None = None
    for column, texts in columns.items():
        doubtful = [row for row, text in texts.items() if is_unclear(text)]
        if not doubtful and not any(
            "," in text and _WITH_DECIMAL_COMMA.fullmatch(text)
            for text in texts.values()
        ):
            # Nothing to decide, and 402.861.200 can be an article number.
            continue
        mark = marks.of(column)
        if mark is None and doubtful:
            mark = _guess(texts, unclear=texts[doubtful[0]], delimiter=delimiter)
            changed = (
                row
                for row in doubtful
                # With a decimal point, 1,200 and 1.200 € stay as they are.
                if mark == "," or _typed(texts[row], comma=False)[0] is CellType.NUMBER
            )
            if unclear is None and (row := next(changed, None)) is not None:
                unclear = row, column
        if mark == ",":
            commas.add(column)
    return commas, unclear


def _guess(
    texts: Mapping[int, str],
    *,
    unclear: str,
    delimiter: str,
) -> DecimalMark:
    """Guess what marks the decimals, for a column where no number shows it."""

    # A semicolon stands between the columns where a comma marks the decimals.
    if delimiter == ";":
        return ","
    # Next to 950, 1.200 is probably more than a thousand, because 1.2 needs no zeros.
    if "." in unclear and any(text.isdigit() for text in texts.values()):
        return ","
    return "."


def _unclear_numbers(text: str, *, row: int, column: int, comma: bool) -> str:
    """Say how a number such as 1.200 was read, because it can also mean another one."""

    read_as, other = two_readings(text, comma=comma)
    return (
        f'"{text}" in {get_column_letter(column + 1)}{row + 1} can mean {read_as} or '
        f"{other}. It was read as {read_as}. If that's wrong, write your numbers like "
        f"{other} and import the file again."
    )


def _typed(text: str, *, comma: bool) -> tuple[CellType, str | float | bool]:
    if comma and _WITH_DECIMAL_COMMA.fullmatch(text):
        text = "".join(with_decimal_point(text).split())
    elif comma and is_unclear(text):
        # Such as 1.200 €.
        text = with_decimal_point(text)

    lowered = text.casefold()
    if lowered in _BOOLEANS:
        return CellType.BOOLEAN, _BOOLEANS[lowered]

    # A leading zero or a plus sign means the text form is significant
    # (postcodes, phone numbers, product codes) — keep it as text. A long ID is text
    # too, because a number only keeps its first 15 digits.
    if (
        text[0] == "+"
        or (len(text) > 1 and text[0] == "0" and text[1] != ".")
        or (len(text) > 15 and text.isdigit())
    ):
        return CellType.STRING, text

    try:
        number = float(text)
    except ValueError:
        return CellType.STRING, text
    if number != number or number in (float("inf"), float("-inf")):
        return CellType.STRING, text
    return CellType.NUMBER, number


def read_csv(
    content: bytes,
    *,
    name: str,
    sheet_name: str = "Sheet1",
    limits: SpreadsheetLimits = DEFAULT_LIMITS,
) -> WorkbookDocument:
    """Convert CSV bytes into a single-sheet workbook."""

    text = _decode(content)
    dialect = _dialect(text[:_SNIFF_BYTES])
    reader = csv.reader(io.StringIO(text, newline=""), dialect)

    # The filled cells by column and row, because a column has to be read as a whole.
    columns: defaultdict[int, dict[int, str]] = defaultdict(dict)
    cell_count = 0
    row_count = 0

    for row_index, row in enumerate(reader):
        ensure(
            row_index < limits.max_rows_per_sheet,
            "rows_truncated",
            f"CSV has more than {limits.max_rows_per_sheet} rows.",
        )
        ensure(
            len(row) <= limits.max_columns_per_sheet,
            "columns_truncated",
            f"CSV has more than {limits.max_columns_per_sheet} columns.",
        )
        for column_index, token in enumerate(row):
            if not (token := token.strip()):
                continue
            columns[column_index][row_index] = token
            cell_count += 1
            ensure(
                cell_count <= limits.max_cells_per_sheet,
                "sheet_too_large",
                f"CSV has more than {limits.max_cells_per_sheet} populated cells.",
            )
        row_count = row_index + 1

    commas, unclear = _decimal_commas(columns, delimiter=dialect.delimiter)
    cells: list[Cell] = []
    for column_index, tokens in columns.items():
        for row_index, token in tokens.items():
            cell_type, value = _typed(token, comma=column_index in commas)
            if isinstance(value, str) and len(value) > limits.max_string_length:
                value = value[: limits.max_string_length]
            cells.append(
                Cell(
                    row=row_index,
                    column=column_index,
                    value=value,
                    type=cell_type,
                )
            )
    # Row by row, like the cells of an Excel file.
    cells.sort(key=lambda cell: (cell.row, cell.column))

    warnings: list[ConversionWarning] = []
    if unclear is not None:
        row_index, column_index = unclear
        warnings.append(
            ConversionWarning(
                code="unclear_numbers",
                message=_unclear_numbers(
                    columns[column_index][row_index],
                    row=row_index,
                    column=column_index,
                    comma=column_index in commas,
                ),
                sheet=sheet_name,
            )
        )
    return WorkbookDocument(
        name=name,
        sheets=[
            Worksheet(
                name=sheet_name,
                index=0,
                row_count=row_count,
                column_count=max(columns, default=-1) + 1,
                cells=cells,
            )
        ],
        warnings=warnings,
    )
