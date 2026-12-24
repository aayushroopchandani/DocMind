"""Numbers the way people write them, such as "5 million", "€200" or "1.300,50".

These are P35 and P36 in docs/known-problems.md. "5 million" counted as 5, €200 was
added to $100 without a word, and 1.200 in a European file became 1.2.

`CsvReaderTests` in tests/test_data_analysis_spreadsheet_io.py has the files, and
`WholeAnswerPathTests` in tests/test_data_analysis_answer_path.py asks whole questions.
"""

from __future__ import annotations

import unittest
from decimal import Decimal
from typing import Any

from scripts.data_analysis_agent.analysis.models import (
    ColumnProfile,
    MixedUnits,
    ProfiledDataType,
)
from scripts.data_analysis_agent.runtime.integration.phase7 import _sheet_notes
from scripts.data_analysis_agent.runtime.models import UnclearNumber
from scripts.data_analysis_agent.runtime.models.plans import PlanDataType
from scripts.data_analysis_agent.runtime.planning.planner import _model_context
from scripts.data_analysis_agent.runtime.planning.service import _mixed_units_message
from scripts.data_analysis_agent.written_numbers import read_number
from tests.test_data_analysis_odd_cells import _prepare
from tests.test_data_analysis_sheet_tables import read_tables
from tests.whole_backend import Question, snapshot_from_the_page


def _column(name: str, *cells: Any) -> tuple[tuple[Any, ...], ...]:
    """Return a sheet with this column, and one with words next to it."""

    return (("Region", name), *zip((f"Region {n}" for n in range(len(cells))), cells))


def _profile_of(name: str, *cells: Any) -> ColumnProfile:
    _, profile = _prepare(*_column(name, *cells)).columns
    return profile


class WordsForZerosTests(unittest.TestCase):
    """P35: the words were read, and then thrown away."""

    def test_a_word_multiplies(self) -> None:
        for text, number in {
            "5 million": 5_000_000,
            "5million": 5_000_000,
            "1.5 lakh": 150_000,
            "3 Crore": 30_000_000,
            "2 thousand": 2_000,
            "$2.5 bn": 2_500_000_000,
            "$5M": 5_000_000,
            "$10K": 10_000,
            "5 k€": 5_000,
            "(5 million)": -5_000_000,
            "9,9 MILLION": 9_900_000,
        }.items():
            with self.subTest(text):
                self.assertEqual(read_number(text), number)

    def test_a_letter_alone_can_mean_something_else(self) -> None:
        for text in ("18K", "4K", "10k", "5 M"):
            with self.subTest(text):
                self.assertIsNone(read_number(text))

    def test_a_column_can_count_in_millions_already(self) -> None:
        for text, number in {"5 million": "5", "7": "7", "500 thousand": "0.5"}.items():
            with self.subTest(text):
                self.assertEqual(
                    read_number(text, unit="USD million"),
                    Decimal(number),
                )

    def test_the_whole_way_to_a_calculation(self) -> None:
        sheet = _prepare(*_column("Sales", 100, "5 million", "$2k", 400))

        self.assertEqual(
            sheet.loaded_as(PlanDataType.DECIMAL, "Sales"),
            [100, 5_000_000, 2_000, 400],
        )


class MixedUnitTests(unittest.TestCase):
    """P35: euros and dollars were added up as if they were the same."""

    def test_two_kinds_in_one_column(self) -> None:
        for name, cells, mixed in (
            ("Sales", ("$100", "€200", 300), ("currencies", "$100", "€200", "B3")),
            # The sheet can also show the sign, while the cell only holds the number.
            (
                "Sales",
                ((100, "$#,##0"), (200, "#,##0 [$€-407]"), 300),
                ("currencies", "$100", "€200", "B3"),
            ),
            ("Sales ($)", (100, 200, "€300"), ("currencies", "100", "€300", "B4")),
            ("Share", ("10%", 0.3, "20%"), ("percentages", "10%", "0.3", "B3")),
            (
                "Value",
                ((1000, '"$"#,##0'), (0.3, "0%"), 12),
                ("percentages", "30%", "$1,000", "B2"),
            ),
        ):
            with self.subTest(cells):
                found = _profile_of(name, *cells).mixed_units
                self.assertIsNotNone(found)
                self.assertEqual((found.kind, *found.examples, found.cell), mixed)

    def test_one_kind_is_fine(self) -> None:
        for name, cells in (
            ("Sales", ("$100", "$200", 300)),
            ("Sales", ("€100", "$0", "€300")),
            ("Sales", ((100, "$#,##0"), (200, "$#,##0.00"), 300)),
            # This format has a language, but no currency.
            ("Sales", ("$100", (200, "[$-409]#,##0"), 300)),
            ("Share", ("10%", (0.2, "0%"), "30%")),
            ("Share", ((0.1, "0%"), (0.2, "0%"), 0.3)),
        ):
            with self.subTest(cells):
                self.assertIsNone(_profile_of(name, *cells).mixed_units)

    def test_a_list_shows_the_signs_and_a_total_uses_the_numbers(self) -> None:
        sheet = _prepare(*_column("Sales", "$100", (200, "€#,##0"), "5 million", 7))

        self.assertEqual(
            sheet.loaded_as(PlanDataType.STRING, "Sales"),
            ["$100", "€200", "5 million", "7"],
        )
        self.assertEqual(
            sheet.loaded_as(PlanDataType.DECIMAL, "Sales"),
            [100, 200, 5_000_000, 7],
        )

    def test_a_month_per_column(self) -> None:
        """The months become one column, and that one is mixed."""

        sheet = _prepare(
            ("Region", "Jan 2025", "Feb 2025"),
            ("North", "$100", "$200"),
            ("South", "€300", "€400"),
        )

        self.assertEqual(
            sheet.loaded_as(PlanDataType.STRING, "Value"),
            ["$100", "$200", "€300", "€400"],
        )

    def test_the_note(self) -> None:
        for mixed, note in (
            (
                MixedUnits(
                    kind="currencies",
                    examples=("$100", "€1,200"),
                    numbers=(100, 1200),
                    cell="B3",
                ),
                '"Sales" has different currencies, such as "$100" and "€1,200" in B3. '
                "Nothing was converted, so they count as 100 and 1,200.",
            ),
            (
                MixedUnits(
                    kind="percentages",
                    examples=("10%", "0.3"),
                    numbers=(10, 0.3),
                ),
                '"Sales" has percentages and other numbers, such as "10%" and "0.3". '
                "Nothing was converted, so they count as 10 and 0.3.",
            ),
        ):
            with self.subTest(mixed.kind):
                self.assertEqual(_mixed_units_message("Sales", mixed), note)

    def test_the_ai_isnt_told(self) -> None:
        """It can't convert currencies, and the values can be private."""

        context = _prepare(*_column("Sales", "$100", "€200")).context
        (summary,) = context.dataset_summaries

        self.assertIsNotNone(summary.columns[1].mixed_units)
        self.assertNotIn("mixed_units", str(_model_context(context)))


class ShownPercentageTests(unittest.TestCase):
    """A cell that shows 20% holds 0.2, but the text "20%" counts as 20."""

    def test_both_count_the_same(self) -> None:
        cells = ((0.1, "0%"), (0.255, "0.0%"))
        for name, more in (("Share", ("30%",)), ("Margin %", (30,))):
            with self.subTest(name):
                sheet = _prepare(*_column(name, *cells, *more))
                self.assertEqual(
                    sheet.loaded_as(PlanDataType.PERCENTAGE, name),
                    [10, 25.5, 30],
                )

    def test_with_only_such_cells_the_number_stays(self) -> None:
        sheet = _prepare(*_column("Discount", (0.1, "0%"), (0.25, "0%")))

        self.assertEqual(
            sheet.loaded_as(PlanDataType.DECIMAL, "Discount"),
            [0.1, 0.25],
        )


class NeighbourTests(unittest.TestCase):
    def test_a_currency_stays_in_its_own_column(self) -> None:
        """The units sold next to "Sales ($)" were dollars too."""

        _, sales, units = _prepare(
            ("Region", "Sales ($)", "Units"),
            ("North", 100, 3),
            ("South", 200, 4),
        ).columns

        self.assertEqual(sales.detected_unit, "USD")
        self.assertIsNone(units.detected_unit)
        self.assertIs(units.inferred_type, ProfiledDataType.INTEGER)


class DecimalCommaTests(unittest.TestCase):
    """P36, for numbers that a sheet holds as text."""

    def _read(self, *cells: Any, name: str = "Sales") -> tuple[list[Any], Any]:
        """Return the numbers for a calculation, and the one that stays unclear."""

        sheet = _column(name, *cells)
        (table,) = read_tables(snapshot_from_the_page(Question("Show sales", sheet)))
        numbers = _prepare(*sheet).loaded_as(PlanDataType.DECIMAL, name)
        return numbers, table.locator.unclear_number

    def test_the_other_numbers_show_what_the_comma_means(self) -> None:
        for cells, numbers in (
            (("1.200", "1.300,50", "950"), [1200, 1300.5, 950]),
            (("1.200", "12,5", "950"), [1200, 12.5, 950]),
            (("1.200", "1.234.567", "950"), [1200, 1_234_567, 950]),
            (("1.200 €", "1.300,50 €", "950 €"), [1200, 1300.5, 950]),
            (("1,250", "0,500", "2,75"), [1.25, 0.5, 2.75]),
            (("1.250", "12.5", "3"), [1.25, 12.5, 3]),
            (("1,200", "1,300.50", "950"), [1200, 1300.5, 950]),
            # 1,200 is a common way to write 1200.
            (("1,200", "3,400", "950"), [1200, 3400, 950]),
        ):
            with self.subTest(cells):
                self.assertEqual(self._read(*cells), (numbers, None))

    def test_another_column_can_show_it(self) -> None:
        for prices, amounts in (
            (("12,50", "8,00"), [1200, 3500]),
            (("12.50", "8.00"), [1.2, 3.5]),
        ):
            with self.subTest(prices):
                sheet = _prepare(
                    ("Region", "Amount", "Price"),
                    ("North", "1.200", prices[0]),
                    ("South", "3.500", prices[1]),
                )
                self.assertEqual(
                    sheet.loaded_as(PlanDataType.DECIMAL, "Amount"),
                    amounts,
                )

    def test_the_user_hears_about_a_guess(self) -> None:
        for cells, numbers, read_as, other in (
            # 1.2 needs no zeros, and prices don't have three decimals.
            (("1.200", "3.500", "950"), [1200, 3500, 950], "1200", "1.2"),
            (("1.200", 950, 700), [1200, 950, 700], "1200", "1.2"),
            (("1.200 €", "3.500 €"), [1200, 3500], "1200", "1.2"),
            (("1.200", "3.000", "2.750"), [1.2, 3, 2.75], "1.2", "1200"),
        ):
            with self.subTest(cells):
                unclear = UnclearNumber(
                    written=cells[0],
                    cell="B2",
                    read_as=read_as,
                    other=other,
                )
                self.assertEqual(self._read(*cells), (numbers, unclear))

    def test_an_article_number_in_another_column_shows_nothing(self) -> None:
        (table,) = read_tables(
            snapshot_from_the_page(
                Question(
                    "Show weights",
                    (
                        ("Article", "Address", "Weight"),
                        ("402.861.200", "192.168.100.101", "1.250"),
                        ("402.861.201", "192.168.100.102", "3.500"),
                    ),
                )
            )
        )

        self.assertEqual(table.rows[0]["c_0003"], "1.250")
        self.assertEqual(table.locator.unclear_number.cell, "C2")

    def test_chapters_and_versions_are_left_alone(self) -> None:
        cells = ("1.200", "Introduction", "Summary", "End")
        (table,) = read_tables(
            snapshot_from_the_page(Question("Show all", _column("Part", *cells)))
        )

        self.assertEqual([row["c_0002"] for row in table.rows], list(cells))
        self.assertIsNone(table.locator.unclear_number)

    def test_the_note(self) -> None:
        (table,) = read_tables(
            snapshot_from_the_page(
                Question("Show sales", _column("Sales", "1.200", "950"))
            )
        )

        self.assertEqual(
            [note.message for note in _sheet_notes([table])],
            [
                '"1.200" in B2 can mean 1200 or 1.2. It was read as 1200. If that\'s '
                "wrong, write your numbers like 1.2."
            ],
        )


if __name__ == "__main__":
    unittest.main()
