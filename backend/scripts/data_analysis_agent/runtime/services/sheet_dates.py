"""Read the dates in a sheet.

A sheet stores a date as a number, the days since 1900, and a CSV file often has text
such as "1/5/2025". The agent used to take both for something else, so sales landed in
the wrong month. This is P31 in docs/known-problems.md.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from typing import Literal

from scripts.data_analysis_agent.analysis.services.profiling.inference import (
    MONTH_NAME,
    MONTH_NUMBERS,
    TIME_OF_DAY,
    calendar_date,
    is_missing,
    normalize_text,
    parse_year_first_date,
)

from ..models import UnclearDate, WorkbookCellType, WorkbookRangeSnapshot


# What comes first in a date such as 5/1/2025.
_FirstPart = Literal["day", "month"]
# The row and the column of a cell.
_Place = tuple[int, int]

# Not part of a date: text in quotes such as the "M" for millions, escaped characters,
# and parts such as [Red]. [h] stays, because it counts hours.
_OTHER_PARTS = re.compile(
    r'"[^"]*"|\\.|[_*].|\[(?!(?:h+|m+|s+)\])[^\]]*\]', re.IGNORECASE
)
# What a formula shows when it goes wrong.
_ERROR = re.compile(r"#(?:N/A|[A-Z0/]+[!?])")
_WEEKDAY = (
    r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\.?,?\s+)?"
)
# A year with two digits needs slashes, because 1.2.24 can be a version number.
_IN_NUMBERS = re.compile(
    r"(?P<first>\d{1,2})(?:(?P<separator>[-/.])(?P<second>\d{1,2})(?P=separator)"
    r"(?P<year>(?:19|20)\d{2})|/(?P<short_second>\d{1,2})/(?P<short_year>\d{2}))"
    + TIME_OF_DAY,
    re.IGNORECASE,
)
_DAY_THEN_MONTH = re.compile(
    rf"{_WEEKDAY}(?P<day>\d{{1,2}})(?:st|nd|rd|th)?[-/.\s]\s*{MONTH_NAME}\.?,?[-/\s]\s*"
    rf"(?P<year>(?:19|20)\d{{2}}|\d{{2}}){TIME_OF_DAY}",
    re.IGNORECASE,
)
_MONTH_THEN_DAY = re.compile(
    rf"{_WEEKDAY}{MONTH_NAME}\.?[-/\s]\s*(?P<day>\d{{1,2}})(?:st|nd|rd|th)?"
    rf"(?:,\s*|[-/\s])(?P<year>(?:19|20)\d{{2}}){TIME_OF_DAY}",
    re.IGNORECASE,
)
# Not "Jan 2025", because that can't mean anything else and is read later on.
_MONTH = re.compile(
    rf"(?P<number>\d{{1,2}})[-/.](?P<year>(?:19|20)\d{{2}})"
    rf"|{MONTH_NAME}\.?(?:[-/\s]'?|')(?P<short_year>\d{{2}})",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class SheetDates:
    """The dates in a table, by row and column, as text such as 2025-01-05."""

    # None is a cell in a date column without a date in it, such as #VALUE!.
    cells: Mapping[_Place, str | None] = field(default_factory=dict)
    # The columns that hold nothing but days. Whole months are a kind of label.
    columns: frozenset[int] = frozenset()
    unclear: UnclearDate | None = None


@dataclass(frozen=True, slots=True)
class _InNumbers:
    """A date such as 5/1/2025, where both 5 and 1 can be the month."""

    text: str
    first: int
    second: int
    year: int

    def read(self, first_is: _FirstPart) -> date | None:
        if first_is == "day":
            return calendar_date(self.year, self.second, self.first)
        return calendar_date(self.year, self.first, self.second)


def cell_kind(
    snapshot: WorkbookRangeSnapshot,
    row: int,
    column: int,
) -> WorkbookCellType | None:
    """Return what a cell holds.

    The number format decides if a number is a date, because it says what the user sees.
    The page marks dates by the same rule, but an older page missed the ones made by a
    formula, and marked times as well.
    """

    kind = snapshot.cell_types[row][column]
    value = snapshot.values[row][column]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        # A date can be written as text too, but then it still has to be read.
        text = WorkbookCellType.STRING if value else WorkbookCellType.BLANK
        return text if kind is WorkbookCellType.DATE else kind
    number_format = snapshot.number_formats[row][column]
    if not number_format:
        return kind
    if _parts(number_format) & {"day", "month", "year"}:
        return WorkbookCellType.DATE
    return WorkbookCellType.NUMBER if kind is WorkbookCellType.DATE else kind


def is_date_text(value: object) -> bool:
    return isinstance(value, str) and _written_date(value) is not None


def read_dates(
    snapshot: WorkbookRangeSnapshot,
    rows: Sequence[int],
    columns: Sequence[int],
    *,
    locale: str,
) -> SheetDates:
    """Return the dates in these rows and columns."""

    cells: dict[_Place, str | None] = {}
    only_days: set[int] = set()
    unclear: UnclearDate | None = None
    for column in columns:
        found = _read_cells(
            snapshot,
            [(row, column) for row in rows],
            usual=_first_part(locale),
        )
        cells.update(found.texts)
        if found.only_days:
            only_days.add(column)
        unclear = unclear or found.unclear
    return SheetDates(cells=cells, columns=frozenset(only_days), unclear=unclear)


def date_names(
    snapshot: WorkbookRangeSnapshot,
    row: int,
    *,
    locale: str,
) -> dict[int, str]:
    """Return the column names that are dates, such as the months across the top."""

    places = [
        (row, column)
        for column in range(snapshot.column_count)
        if cell_kind(snapshot, row, column) is WorkbookCellType.DATE
        or is_date_text(value := snapshot.values[row][column])
        or (isinstance(value, str) and _MONTH.fullmatch(value.strip()))
    ]
    found = _read_cells(snapshot, places, usual=_first_part(locale))
    names = {column: text for (_, column), text in found.texts.items() if text}
    if len(names) > 1 and all(name[7:] in {"", "-01"} for name in names.values()):
        # The first days of several months stand for these months.
        return {column: name[:7] for column, name in names.items()}
    return names


@dataclass(frozen=True, slots=True)
class _Dates:
    texts: Mapping[_Place, str | None] = field(default_factory=dict)
    only_days: bool = False
    unclear: UnclearDate | None = None


def _read_cells(
    snapshot: WorkbookRangeSnapshot,
    places: Sequence[_Place],
    *,
    usual: _FirstPart,
) -> _Dates:
    """Read the dates in cells that belong together, such as those of one column."""

    cells: dict[_Place, date] = {}
    written: dict[_Place, date | _InNumbers] = {}
    empty: list[_Place] = []
    others: dict[_Place, object] = {}
    for place in places:
        row, column = place
        value = snapshot.values[row][column]
        if is_missing(value):
            continue
        if cell_kind(snapshot, row, column) is WorkbookCellType.DATE:
            if (day := _day_number_to_date(value)) is not None:
                cells[place] = day
            else:
                empty.append(place)
        elif isinstance(value, str) and (found := _written_date(value)) is not None:
            written[place] = found
        elif isinstance(value, str) and _ERROR.fullmatch(value):
            empty.append(place)
        else:
            others[place] = value

    formats = [snapshot.number_formats[row][column] for row, column in cells]
    if others and not written and (months := _read_months(others)):
        texts = _as_texts(cells, formats=formats)
        if all(len(text) == 7 for text in texts.values()):
            return _Dates(texts={**dict.fromkeys(empty), **texts, **months})

    in_numbers = [item for item in written.values() if isinstance(item, _InNumbers)]
    fitting = _fitting(in_numbers)
    only_dates = not others
    if not only_dates or not fitting:
        # Either a word such as "TBD" is among them, or no order fits all of them, such
        # as 13/01/2025 and 01/13/2025. Half a column of dates only causes trouble.
        only_dates = only_dates and not written
        written, in_numbers = {}, []
    if not cells and not written:
        return _Dates()

    proven: _FirstPart | None = None
    if written and len(fitting) == 1:
        proven = fitting[0]
    elif not written and _came_day_first(cells.values(), formats):
        proven = "day"
    first_is = proven or usual
    unclear: UnclearDate | None = None
    if proven:
        swapped = _misread_cells(cells, formats, in_numbers, proven)
        cells |= swapped
        unclear = _first_unclear(
            (_as_shown(day, proven) for day in swapped.values()), proven
        )
    elif not written:
        unclear = _unclear_cells(cells.values(), formats, usual)
    elif in_numbers and all("." in item.text.split()[0] for item in in_numbers):
        # Dates with dots always start with the day.
        first_is = "day"
    else:
        unclear = _first_unclear(in_numbers, first_is)

    days = cells | {
        place: day
        for place, item in written.items()
        if (day := item if isinstance(item, date) else item.read(first_is)) is not None
    }
    texts = _as_texts(days, formats=[] if written else formats)
    return _Dates(
        texts={**dict.fromkeys(empty), **texts},
        only_days=only_dates and all(len(text) == 10 for text in texts.values()),
        unclear=unclear,
    )


def _came_day_first(
    days: Collection[date],
    formats: Sequence[str | None],
) -> bool:
    """Tell if cells that show the month first were typed or pasted with the day first.

    The page takes 01/02/2025 for 2 January. A pasted cell then only keeps its own
    format if both orders give the same day, such as 01/01/2025. So if just those cells
    show the day first, the others were misread. The same goes for 01.02.2025, because
    dates with dots always start with the day.
    """

    kept = [
        day
        for day, number_format in zip(days, formats, strict=True)
        if _shown_first(number_format) == "day"
    ]
    if kept:
        return all(day.day == day.month for day in kept)
    return all(
        _shown_first(number_format) == "month" and "." in _code(number_format or "")
        for number_format in formats
    )


def _misread_cells(
    cells: Mapping[_Place, date],
    formats: Sequence[str | None],
    written: Sequence[_InNumbers],
    first_is: _FirstPart,
) -> dict[_Place, date]:
    """Return the right dates for cells that were read in the wrong order.

    Someone types 05/01/2025 and 13/01/2025 for two days in January. With an American
    setting, the first becomes 1 May, and the second stays text. So the text shows that
    the day comes first, and all the days that were misread are below 13.
    """

    misread = {
        place: day
        for (place, day), number_format in zip(cells.items(), formats, strict=True)
        if _shown_first(number_format) == _other(first_is)
    }
    if any(day.day > 12 for day in misread.values()) or any(
        item.read(_other(first_is)) is not None for item in written
    ):
        return {}
    return {
        place: day.replace(month=day.day, day=day.month)
        for place, day in misread.items()
    }


def _unclear_cells(
    days: Collection[date],
    formats: Sequence[str | None],
    usual: _FirstPart,
) -> UnclearDate | None:
    """Return a date that the user can take for another one, such as 5/1/2025.

    Only if the cells show it in an unusual order, and no day is above 12.
    """

    shown_first = _other(usual)
    if any(_shown_first(number_format) != shown_first for number_format in formats):
        return None
    if any(day.day > 12 for day in days):
        return None
    return _first_unclear((_as_shown(day, shown_first) for day in days), shown_first)


def _day_number_to_date(value: object) -> date | None:
    """Turn 45662 into 5 January 2025. The time of day comes after the point."""

    assert isinstance(value, (int, float))
    # Some formulas end just below a whole day.
    days = int(value + 1e-6)
    # Below 1 it's only a time, and sheets end with the year 9999.
    if not 1 <= days <= 2_958_465:
        return None
    # Sheets count a 29 February 1900, which never existed.
    return date(1899, 12, 30) + timedelta(days=days if days > 60 else days + 1)


def _written_date(value: str) -> date | _InNumbers | None:
    text = normalize_text(value)
    if len(text) > 60 or not any(character.isdigit() for character in text):
        return None
    if (day := parse_year_first_date(text)) is not None:
        return day
    if match := _IN_NUMBERS.fullmatch(text):
        found = _InNumbers(
            text=text,
            first=int(match["first"]),
            second=int(match["second"] or match["short_second"]),
            year=_full_year(match["year"] or match["short_year"]),
        )
        fits = found.read("day") is not None or found.read("month") is not None
        return found if fits else None
    match = _DAY_THEN_MONTH.fullmatch(text) or _MONTH_THEN_DAY.fullmatch(text)
    if match is None:
        return None
    return calendar_date(
        _full_year(match["year"]),
        MONTH_NUMBERS[match["month"][:3].casefold()],
        int(match["day"]),
    )


def _read_months(cells: Mapping[_Place, object]) -> dict[_Place, str]:
    """Read months such as 01/2025 and Jan-25, if there is nothing else in the cells.

    Jan-25 can also be a day. But then there are more different numbers than months.
    """

    months: dict[_Place, date] = {}
    short: list[date] = []
    for place, value in cells.items():
        if (
            not isinstance(value, str)
            or (match := _MONTH.fullmatch(normalize_text(value))) is None
        ):
            return {}
        name = match["month"]
        month = calendar_date(
            _full_year(match["year"] or match["short_year"]),
            MONTH_NUMBERS[name[:3].casefold()] if name else int(match["number"]),
            1,
        )
        if month is None:
            return {}
        months[place] = month
        if name:
            short.append(month)
    if len({month.year for month in short}) > len({month.month for month in short}):
        return {}
    return {place: month.isoformat()[:7] for place, month in months.items()}


def _full_year(text: str) -> int:
    """Read 25 as 2025 and 85 as 1985, as Excel does."""

    year = int(text)
    if year >= 100:
        return year
    return year + (1900 if year >= 30 else 2000)


def _fitting(dates: Sequence[_InNumbers]) -> tuple[_FirstPart, ...]:
    """Return the orders in which all of these are real dates."""

    orders: tuple[_FirstPart, ...] = ("day", "month")
    return tuple(
        first_is
        for first_is in orders
        if all(item.read(first_is) is not None for item in dates)
    )


def _first_part(locale: str) -> _FirstPart:
    """Tell what comes first in 5/1/2025 where the user lives.

    The language of the browser is the best hint. Plain "en" is the American one. The
    page has the same rule for dates that are typed into a sheet, in `day-first.ts`.
    """

    language, *others = locale.replace("_", "-").split("-")
    month_first = (
        not {"US", "CA", "PH"}.isdisjoint(part.upper() for part in others)
        or language in {"ja", "ko", "zh"}
        or locale == "en"
    )
    return "month" if month_first else "day"


def _first_unclear(
    dates: Iterable[_InNumbers],
    first_is: _FirstPart,
) -> UnclearDate | None:
    """Return the first date that is another day in the other order."""

    for item in dates:
        day = item.read(first_is)
        if day is not None and day != item.read(_other(first_is)):
            return UnclearDate(written=item.text, read_as=day.isoformat())
    return None


def _other(first_is: _FirstPart) -> _FirstPart:
    return "month" if first_is == "day" else "day"


def _as_shown(day: date, first_is: _FirstPart) -> _InNumbers:
    first, second = (day.day, day.month) if first_is == "day" else (day.month, day.day)
    return _InNumbers(f"{first}/{second}/{day.year}", first, second, day.year)


def _code(number_format: str) -> str:
    return _OTHER_PARTS.sub("", number_format).split(";")[0].casefold()


@lru_cache(maxsize=512)
def _parts(number_format: str) -> frozenset[str]:
    """Return what a format shows, such as {"day", "month", "year"} for d/m/yyyy."""

    code = _code(number_format)
    parts = {
        name
        for letter, name in (("d", "day"), ("y", "year"), ("h", "time"), ("s", "time"))
        if letter in code
    }
    # In h:mm, the m stands for minutes. [m] counts minutes too.
    if "mmm" in code or ("m" in code and "time" not in parts and "[m" not in code):
        parts.add("month")
    return frozenset(parts)


def _shown_first(number_format: str | None) -> _FirstPart | None:
    """Tell what comes first in a format such as d/m/yyyy.

    None if the format makes it clear, such as d mmm yyyy or yyyy-mm-dd.
    """

    order = re.match(
        r"[^a-z]*(d{1,2}|m{1,2})[^a-z]*(d{1,2}|m{1,2})[^a-z]*y",
        _code(number_format or ""),
    )
    if order is None or order[1][0] == order[2][0]:
        return None
    return "day" if order[1][0] == "d" else "month"


def _as_texts(
    days: Mapping[_Place, date],
    *,
    formats: Sequence[str | None],
) -> dict[_Place, str]:
    """Write dates as 2025-01-05, or as 2025-01 if they are whole months.

    A sheet stores "Jan 2025" as the first of January. If the days differ, the format
    only hides them, and they still count.
    """

    shown = [_parts(number_format or "") for number_format in formats]
    are_months = (
        bool(shown)
        and all("month" in parts and "day" not in parts for parts in shown)
        and all(day.day == 1 for day in days.values())
    )
    return {
        place: day.isoformat()[: 7 if are_months else 10]
        for place, day in days.items()
    }
