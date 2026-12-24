"""How the dates in a sheet are read, before anything is calculated.

This is P31 in docs/known-problems.md. A sheet stores a date as a number, and the agent
took 2025 for 2095. Dates typed as text became a year, another month, or nothing.
"""

from __future__ import annotations

import re
import unittest
from datetime import date
from typing import Any, NamedTuple

from scripts.data_analysis_agent.runtime.models import (
    DatasetColumnType,
    TabularDataset,
    UnclearDate,
    WorkbookRangeSnapshot,
)
from tests.test_data_analysis_sheet_tables import read_tables


_AMERICAN, _BRITISH = "en-US", "en-GB"


class Cell(NamedTuple):
    """A cell that shows something else than the number in it."""

    value: Any
    number_format: str | None = None
    formula: str | None = None


def _day(year: int, month: int, day: int, number_format: str = "yyyy-mm-dd") -> Cell:
    return Cell((date(year, month, day) - date(1899, 12, 30)).days, number_format)


def _tables(*rows: tuple[Any, ...], locale: str = _AMERICAN) -> list[TabularDataset]:
    """Read a sheet in which the first row has the names, as the page sends it."""

    cells = [
        [cell if isinstance(cell, Cell) else Cell(cell) for cell in row] for row in rows
    ]
    has_names = all(cell.value is not None for cell in cells[0])
    return read_tables(
        WorkbookRangeSnapshot(
            range_a1=f"A1:{chr(64 + len(cells[0]))}{len(cells)}",
            values=[[cell.value for cell in row] for row in cells],
            formulas=[[cell.formula for cell in row] for row in cells],
            cell_types=[[_mark(cell) for cell in row] for row in cells],
            number_formats=[[cell.number_format for cell in row] for row in cells],
            column_headers=[str(cell.value) for cell in cells[0]] if has_names else (),
            header_row_index=0 if has_names else None,
            row_count=len(cells),
            column_count=len(cells[0]),
        ),
        locale=locale,
    )


def _mark(cell: Cell) -> str:
    """Mark a cell as the page does. That isn't always right."""

    if cell.formula:
        return "formula"
    if cell.value is None:
        return "blank"
    if isinstance(cell.value, str):
        return "error" if cell.value.startswith("#") else "string"
    looks_like_a_date = re.search(
        r"(^|[^a-z])(y{2,4}|m{1,4}|d{1,4})([^a-z]|$)",
        cell.number_format or "",
        re.IGNORECASE,
    )
    return "date" if looks_like_a_date else "number"


def _column(*cells: Any, locale: str = _AMERICAN) -> TabularDataset:
    """Read these cells as the first column of a table with sales."""

    names = ("Date", "Sales")
    (table,) = _tables(names, *((cell, 10) for cell in cells), locale=locale)
    return table


def _read(*cells: Any, locale: str = _AMERICAN) -> list[Any]:
    table = _column(*cells, locale=locale)
    return [next(iter(row.values())) for row in table.rows]


class DateCellTests(unittest.TestCase):
    def test_a_date_cell_is_a_day(self) -> None:
        for cell in (
            Cell(45662, "yyyy-mm-dd"),
            Cell(45662, "m/d/yyyy"),
            Cell(45662, "[$-809]dddd, d mmmm yyyy"),
            Cell(45662.9375, "yyyy-mm-dd hh:mm"),
            Cell(45662, "yyyy/mm/dd;@", "=TODAY()"),
        ):
            with self.subTest(cell):
                table = _column(cell, _day(2025, 1, 17))

                self.assertEqual(table.columns[0].type, DatasetColumnType.DATE)
                self.assertEqual(
                    [row["c_0001"] for row in table.rows],
                    ["2025-01-05", "2025-01-17"],
                )

    def test_the_first_and_the_last_day_of_a_sheet(self) -> None:
        """Sheets count a 29 February 1900 as number 60. It never existed."""

        self.assertEqual(
            _read(*(Cell(number, "yyyy-mm-dd") for number in (1, 59, 61, 2_958_465))),
            ["1900-01-01", "1900-02-28", "1900-03-01", "9999-12-31"],
        )

    def test_numbers_that_only_look_like_dates(self) -> None:
        for cell in (
            Cell(1_250_000, '#,##0.0,,"M"'),
            Cell(12.5, '0.0" d"'),
            Cell(-3, "[Red]0.00"),
            Cell(0.4375, "h:mm"),
            Cell(1.5, "[h]:mm:ss"),
            Cell(45662),
        ):
            with self.subTest(cell):
                table = _column(cell, cell)

                self.assertEqual(table.columns[0].type, DatasetColumnType.NUMBER)
                self.assertEqual(table.rows[0]["c_0001"], cell.value)

    def test_whole_months(self) -> None:
        """A sheet stores "Jan 2025" as the first of January."""

        months = [_day(2025, month, 1, "mmm yyyy") for month in (1, 2, 12)]
        self.assertEqual(_read(*months), ["2025-01", "2025-02", "2025-12"])
        # Someone only hid the days here, and they still count.
        self.assertEqual(
            _read(*months, _day(2025, 1, 17, "mmm yyyy"))[-2:],
            ["2025-12-01", "2025-01-17"],
        )

    def test_a_formula_without_a_date(self) -> None:
        self.assertEqual(
            _read(
                Cell(45662, "yyyy-mm-dd", "=A9"),
                Cell("#VALUE!", "yyyy-mm-dd", "=A10"),
                Cell(0, "yyyy-mm-dd", "=A11"),
            ),
            # A cell with 0 in it looks empty. The user can still see an error.
            ["2025-01-05", "#VALUE!", None],
        )


class WrittenDateTests(unittest.TestCase):
    """A CSV file has text instead of date cells."""

    def test_every_common_way_to_write_a_day(self) -> None:
        for fifth, seventeenth in (
            ("2025-01-05", "2025-01-17"),
            ("2025/1/5", "2025/1/17"),
            ("2025-01-05 10:30:00", "2025-01-17 23:15:00"),
            ("2025-01-05T10:30:00Z", "2025-01-17T23:15:00+05:30"),
            ("1/5/2025", "1/17/2025"),
            ("01/05/25", "01/17/25"),
            ("1/5/2025 9:30 PM", "1/17/2025 9:30 AM"),
            ("05/01/2025", "17/01/2025"),
            ("05-01-2025", "17-01-2025"),
            ("05.01.2025", "17.01.2025"),
            ("5 Jan 2025", "17 January 2025"),
            ("05-Jan-25", "17-Jan-25"),
            ("5th January, 2025", "17th January, 2025"),
            ("Jan 5, 2025", "January 17, 2025"),
            ("Sunday, January 5, 2025", "Friday, January 17, 2025"),
        ):
            with self.subTest(fifth):
                table = _column(fifth, seventeenth)

                self.assertEqual(table.columns[0].type, DatasetColumnType.DATE)
                self.assertEqual(
                    [row["c_0001"] for row in table.rows],
                    ["2025-01-05", "2025-01-17"],
                )
                self.assertIsNone(table.locator.unclear_date)

    def test_a_date_that_can_mean_two_days(self) -> None:
        """The user's language decides, and the user hears about it."""

        # `verify-sheet-dates.mjs` has the same list for dates typed on the page.
        for day, locales in {
            "2025-02-01": (_BRITISH, "en-IN", "en-ZA", "de", "pt-BR", "sv"),
            "2025-01-02": (_AMERICAN, "en", "en-CA", "es-US", "en-PH", "ja"),
        }.items():
            for locale in locales:
                with self.subTest(locale):
                    table = _column("05/05/2025", "01/02/2025", locale=locale)

                    self.assertEqual(
                        [row["c_0001"] for row in table.rows],
                        ["2025-05-05", day],
                    )
                    self.assertEqual(
                        table.locator.unclear_date,
                        UnclearDate(written="01/02/2025", read_as=day),
                    )

    def test_dots_come_with_the_day_first(self) -> None:
        table = _column("01.02.2025", "03.02.2025")

        self.assertEqual(table.rows[0]["c_0001"], "2025-02-01")
        self.assertIsNone(table.locator.unclear_date)

    def test_a_word_among_the_dates(self) -> None:
        """P32: the word stays, and it doesn't keep the others from being dates."""

        for cells in (
            ("1/5/2025", "TBD", "1/17/2025"),
            (_day(2025, 1, 5), "TBD", _day(2025, 1, 17)),
        ):
            table = _column(*cells)

            self.assertEqual(
                [row["c_0001"] for row in table.rows],
                ["2025-01-05", "TBD", "2025-01-17"],
            )

    def test_columns_that_stay_as_they_are(self) -> None:
        for name, cells in {
            "no order fits both": ("13/01/2025", "01/13/2025"),
            "mostly words": ("1/5/2025", "TBD", "later"),
            "no real days": ("31/02/2025", "45/13/2025"),
            "versions": ("1.2.24", "1.3.24"),
            "text with dates": ("Paid on 1/5/2025", "Call back"),
        }.items():
            with self.subTest(name):
                table = _column(*cells)

                self.assertEqual(table.columns[0].type, DatasetColumnType.STRING)
                self.assertEqual([row["c_0001"] for row in table.rows], list(cells))

    def test_months(self) -> None:
        self.assertEqual(_read("Jan-25", "Dec-24"), ["2025-01", "2024-12"])
        self.assertEqual(_read("Sept '25", "Oct '25"), ["2025-09", "2025-10"])
        self.assertEqual(_read("01/2025", "1/2024"), ["2025-01", "2024-01"])
        # Three different numbers in one month are days.
        days = ["Jan-05", "Jan-17", "Jan-31"]
        self.assertEqual(_read(*days), days)


class DifferentSettingTests(unittest.TestCase):
    """The page reads 05/01/2025 as 1 May, and leaves 13/01/2025 as text."""

    def test_the_text_shows_what_was_meant(self) -> None:
        table = _column(
            _day(2025, 5, 1, "m/d/yyyy"),
            _day(2025, 2, 1, "m/d/yyyy"),
            "13/01/2025",
            locale=_BRITISH,
        )

        self.assertEqual(
            [row["c_0001"] for row in table.rows],
            ["2025-01-05", "2025-01-02", "2025-01-13"],
        )
        self.assertEqual(
            table.locator.unclear_date,
            UnclearDate(written="5/1/2025", read_as="2025-01-05"),
        )

    def test_dates_that_were_pasted_with_the_day_first(self) -> None:
        """The page made 2 January of a pasted 01/02/2025, and showed it as such."""

        for name, (first, second) in {
            # Only a day that is the same in both orders keeps its own format.
            "British": ("dd/mm/yyyy", "mm/dd/yyyy"),
            "German": ("dd.mm.yyyy", "mm.dd.yyyy"),
            # Nobody writes the month first with dots.
            "all with dots": ("m.d.yyyy", "m.d.yyyy"),
        }.items():
            for locale in (_BRITISH, _AMERICAN):
                with self.subTest(name, locale=locale):
                    table = _column(
                        _day(2025, 1, 1, first),
                        _day(2025, 1, 2, second),
                        _day(2025, 1, 3, second),
                        locale=locale,
                    )

                    self.assertEqual(
                        [row["c_0001"] for row in table.rows],
                        ["2025-01-01", "2025-02-01", "2025-03-01"],
                    )
                    self.assertEqual(
                        table.locator.unclear_date,
                        UnclearDate(written="1/2/2025", read_as="2025-02-01"),
                    )

    def test_cells_that_were_read_right(self) -> None:
        for name, cells in {
            # The page can't have misread 25 January.
            "a day above 12": (_day(2025, 1, 25, "m/d/yyyy"), "13/01/2025"),
            # The page would have turned this text into a date.
            "text that was never read": (
                _day(2025, 5, 1, "m/d/yyyy"),
                "13/01/2025",
                "02/01/2025",
            ),
            "a clear format": (_day(2025, 5, 1, "yyyy-mm-dd"), "13/01/2025"),
            "two formats, but both were read right": (
                _day(2025, 5, 1, "m/d/yyyy"),
                _day(2025, 5, 2, "d/m/yyyy"),
            ),
            "dots in the format of a file": (
                _day(2025, 5, 1, "mm\\.dd\\.yyyy"),
                _day(2025, 5, 25, "mm\\.dd\\.yyyy"),
            ),
        }.items():
            with self.subTest(name):
                table = _column(*cells, locale=_BRITISH)

                first = date(1899, 12, 30).toordinal() + cells[0].value
                self.assertEqual(
                    table.rows[0]["c_0001"],
                    date.fromordinal(first).isoformat(),
                )
                self.assertIsNone(table.locator.unclear_date)

    def test_the_user_hears_about_an_unusual_order(self) -> None:
        cells = [_day(2025, 5, 1, "m/d/yyyy"), _day(2025, 2, 1, "m/d/yyyy")]
        unclear = UnclearDate(written="5/1/2025", read_as="2025-05-01")

        self.assertEqual(
            _column(*cells, locale=_BRITISH).locator.unclear_date,
            unclear,
        )
        self.assertIsNone(_column(*cells, locale=_AMERICAN).locator.unclear_date)
        with_a_clear_one = [*cells, _day(2025, 1, 25, "m/d/yyyy")]
        self.assertIsNone(
            _column(*with_a_clear_one, locale=_BRITISH).locator.unclear_date
        )


class DateNameTests(unittest.TestCase):
    """Months across the top of a sheet are cells too, not only text."""

    def _names(self, *names: Any, locale: str = _AMERICAN) -> list[str]:
        (table,) = _tables(
            ("Region", *names),
            ("North", *(100 for _ in names)),
            ("South", *(80 for _ in names)),
            locale=locale,
        )
        self.assertEqual(len(table.rows), 2)
        return [column.label for column in table.columns[1:]]

    def test_months(self) -> None:
        for name, cells in {
            "typed": [_day(2025, month, 1, "mmm yyyy") for month in (1, 2)],
            "typed as days": [_day(2025, month, 1, "m/d/yyyy") for month in (1, 2)],
            "made by a formula": [
                Cell(45658, "mmm-yy", "=DATE(2025,1,1)"),
                Cell(45689, "mmm-yy", "=EDATE(B1,1)"),
            ],
            "text": ["2025-01-01", "2025-02-01"],
            "short text": ["Jan-25", "Feb-25"],
        }.items():
            with self.subTest(name):
                self.assertEqual(self._names(*cells), ["2025-01", "2025-02"])

    def test_other_names(self) -> None:
        weeks = [_day(2025, 1, day, "d mmm") for day in (6, 13)]
        self.assertEqual(
            self._names(*weeks, "Total"),
            ["2025-01-06", "2025-01-13", "Total"],
        )
        self.assertEqual(self._names("2024", "Jan 2025"), ["2024", "Jan 2025"])

    def test_the_second_table_of_a_sheet(self) -> None:
        """The page only looks for names in the first row of a sheet."""

        empty = (None, None, None)
        first = (("Product", "Units", "Price"), ("Laptop", 3, 900))
        months = ("Region", *(_day(2025, month, 1, "mmm yyyy") for month in (1, 2)))
        _, regions = _tables(*first, empty, months, ("North", 100, 120))

        self.assertEqual(
            [column.label for column in regions.columns],
            ["Region", "2025-01", "2025-02"],
        )
        self.assertEqual(
            [tuple(row.values()) for row in regions.rows],
            [("North", 100, 120)],
        )

        # Days in every row are no names, so the first row counts too.
        days = [(_day(2025, 1, day), "North", day) for day in (5, 6)]
        *_, sales = _tables(*first, empty, *days)
        self.assertEqual(len(sales.rows), 2)


class RowsWithDatesTests(unittest.TestCase):
    def test_a_last_sale_that_equals_the_others_is_no_total(self) -> None:
        days = [_day(2025, 1, day) for day in (5, 6, 7)]
        (table,) = _tables(("Date", "Sales"), *zip(days, (100, 50, 150)))

        self.assertEqual(len(table.rows), 3)
        self.assertEqual(table.locator.total_rows_excluded, 0)

    def test_dates_below_an_empty_row(self) -> None:
        above = [(_day(2025, 1, 5), 100), (_day(2025, 1, 6), 50)]
        for name, first, below in (
            ("cells", above, (_day(2025, 1, 7), 70)),
            ("cells, then text", above, ("13/01/2025", 70)),
            ("text", [("1/5/2025", 100), ("1/6/2025", 50)], ("1/7/2025", 70)),
            ("text, then a word", [("1/5/2025", 100), ("TBD", 50)], ("TBD", 70)),
        ):
            with self.subTest(name):
                (table,) = _tables(("Date", "Sales"), *first, (None, None), below)

                self.assertEqual(sum(row["c_0002"] or 0 for row in table.rows), 220)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
