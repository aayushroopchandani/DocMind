"""Which rows of a sheet count, before anything is calculated.

These are P33 and P34 in docs/known-problems.md. A Total row counted twice, and rows
below an empty row weren't counted at all. The answers looked fine and were wrong.
"""

from __future__ import annotations

import unittest
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from scripts.data_analysis_agent.runtime.models import (
    SpreadsheetContext,
    TabularDataset,
    WorkbookRangeSnapshot,
    canonical_snapshot_hash,
)
from scripts.data_analysis_agent.runtime.services.workbook_context import (
    _sheet_tables,
    _snapshot_to_tabular,
)
from tests.whole_backend import Question, snapshot_from_the_page


_NAMES = ("Region", "Sales")
_EMPTY = (None, None)
_SALES = (("North", 100), ("South", 140), ("East", 90), ("West", 60))
_MORE_SALES = (("North", 130), ("South", 70), ("East", 45), ("West", 80))


def _read(
    *sheet: tuple[Any, ...],
    question: str = "Show sales by region",
    formulas: Mapping[tuple[int, int], str] | None = None,
) -> list[TabularDataset]:
    snapshot = snapshot_from_the_page(Question(question, sheet))
    if formulas:
        cells = [list(row) for row in snapshot.formulas]
        for (row, column), formula in formulas.items():
            cells[row][column] = formula
        snapshot = snapshot.model_copy(update={"formulas": tuple(map(tuple, cells))})
    return read_tables(snapshot, question=question)


def read_tables(
    snapshot: WorkbookRangeSnapshot,
    *,
    question: str = "Show sales by region",
    locale: str = "en-US",
) -> list[TabularDataset]:
    """Return the tables that the agent gets from this sheet."""

    context = SpreadsheetContext(
        workbook_id="workbook-1",
        workbook_name="Sales 2025",
        client_revision=1,
        worksheet_id="sheet-1",
        worksheet_name="Sheet1",
        used_range=snapshot.range_a1,
        snapshot_range=snapshot.range_a1,
        snapshot_hash=canonical_snapshot_hash(snapshot),
        snapshot=snapshot,
        locale=locale,
        timezone="UTC",
        captured_at=datetime.now(timezone.utc),
    )
    return [
        _snapshot_to_tabular(
            user_id="user-1",
            workspace_id="workspace-1",
            artifact_id="workbook-1",
            artifact_version_id="version-1",
            context=context,
            snapshot=table,
            max_columns=50,
            question=question,
            may_belong_above=may_belong_above,
        )
        for table, may_belong_above in _sheet_tables(
            snapshot,
            split_tables=True,
            max_datasets=10,
        )
    ]


def _rows(table: TabularDataset) -> list[tuple[Any, ...]]:
    """Return the rows with something in them. Cleaning drops the others later."""

    rows = [tuple(row.values()) for row in table.rows]
    return [row for row in rows if any(value is not None for value in row)]


class TotalRowTests(unittest.TestCase):
    """P33: a row that repeats what the other rows add up to doesn't count."""

    def _assert_left_out(self, *totals: tuple[Any, ...], **options: Any) -> None:
        (table,) = _read(_NAMES, *_SALES, *totals, **options)

        self.assertEqual(_rows(table), list(_SALES))
        self.assertEqual(table.locator.total_rows_excluded, len(totals))

    def test_total_rows_are_left_out(self) -> None:
        self._assert_left_out(("Total", 390))
        self._assert_left_out(("Grand total:", 390))
        self._assert_left_out(("Total 2025", 390))
        # Not the column that is asked for, but the row under it.
        self._assert_left_out(("Total sales", 390), question="What are the total sales?")
        # Rounded by hand, or typed before one of the sales changed.
        self._assert_left_out(("Total 2025", 390.2))
        self._assert_left_out(("Total", 350))
        self._assert_left_out((None, 390))

    def test_a_formula_shows_that_a_row_is_a_total(self) -> None:
        self._assert_left_out(("Gesamt", 390), formulas={(5, 1): "=SUM(B2:B5)"})
        self._assert_left_out(
            ("Total", 390),
            ("Average", 97.5),
            formulas={(5, 1): "=SUM($B$2:$B$5)", (6, 1): "=AVERAGE(B2:B5)"},
        )

    def test_totals_between_the_rows(self) -> None:
        north, south = _SALES[:2]
        (table,) = _read(
            _NAMES,
            north,
            ("North", 130),
            ("Total North", 230),
            south,
            ("South", 70),
            ("Total South", 210),
            ("Grand total", 440),
        )

        self.assertEqual(
            _rows(table),
            [north, ("North", 130), south, ("South", 70)],
        )
        self.assertEqual(table.locator.total_rows_excluded, 3)

    def test_an_average_price_in_the_total_row(self) -> None:
        (table,) = _read(
            ("Product", "Units", "Price", "Sales"),
            ("Laptop", 2, 10, 20),
            ("Phone", 3, 12, 36),
            ("Total 2025", 5, 11, 56),
        )

        self.assertEqual(len(_rows(table)), 2)

    def test_real_rows_stay(self) -> None:
        for name, sheet in {
            "a product called Total Care": (
                ("Product", "Sales"),
                ("Laptop", 300),
                ("Total Care", 50),
                ("Phone", 20),
            ),
            "the same product, once as many units as the row above": (
                ("Product", "Units", "Sales"),
                ("Laptop", 1, 300),
                ("Total Care", 1, 50),
            ),
            "damage that is partial or total": (
                ("Damage", "Cost"),
                ("Partial", 100),
                ("Total", 500),
                ("Partial", 50),
                ("Total", 800),
            ),
            "a sale without a region": (_NAMES, *_SALES, (None, 90)),
            "a region with exactly the sum of the others": (
                _NAMES,
                ("North", 100),
                ("South", 140),
                ("East", 240),
            ),
        }.items():
            with self.subTest(name):
                (table,) = _read(*sheet)
                self.assertEqual(_rows(table), list(sheet[1:]))

    def test_amounts_that_are_stored_as_text(self) -> None:
        """CSV files often have them."""

        sales = (("North", "$100"), ("North", "$1,130"), ("South", "$50"))
        (table,) = _read(
            _NAMES,
            *sales[:2],
            ("Total North", "$1,230"),
            sales[2],
            ("Total South", "$50"),
            (None, "$1,280"),
        )

        self.assertEqual(_rows(table), list(sales))

    def test_formulas_that_do_not_sum_up_this_table(self) -> None:
        months = (("Jan", 100), ("Feb", 140), ("Mar", 90))
        (summary,) = _read(
            ("Month", "Sales"),
            *months,
            formulas={
                (row, 1): f"=SUM({month}!B2:B32)"
                for row, (month, _) in enumerate(months, 1)
            },
        )
        self.assertEqual(_rows(summary), list(months))

        (numbered,) = _read(
            ("No", "Sales"),
            (1, 100),
            (2, 140),
            (3, 90),
            formulas={(2, 0): "=MAX(A$2:A2)+1", (3, 0): "=MAX(A$2:A3)+1"},
        )
        self.assertEqual(len(_rows(numbered)), 3)

        regions, orders = _read(
            _NAMES,
            ("North", 230),
            ("South", 50),
            _EMPTY,
            ("Order", "Amount"),
            ("A1", 100),
            ("A2", 130),
            ("A3", 50),
            formulas={(1, 1): "=SUM(B6:B7)", (2, 1): "=SUM(B8:B8)"},
        )
        self.assertEqual(_rows(regions), [("North", 230), ("South", 50)])
        self.assertEqual(len(_rows(orders)), 3)

    def test_a_running_total_is_a_column_and_not_a_row(self) -> None:
        (table,) = _read(
            ("Region", "Sales", "Running total"),
            ("North", 100, 100),
            ("South", 140, 240),
            ("East", 90, 330),
            formulas={
                (1, 2): "=SUM(B$2:B2)",
                (2, 2): "=SUM(B$2:B3)",
                (3, 2): "=SUM(B$2:B4)",
            },
        )

        self.assertEqual(len(_rows(table)), 3)

    def test_a_subtotal_stays_if_the_question_asks_for_it(self) -> None:
        """Nothing else in this sheet says which rows are assets."""

        sheet = (
            ("Item", "2024"),
            ("Cash", 10),
            ("Property", 50),
            ("Total assets", 60),
            ("Loans", 40),
            ("Total liabilities", 40),
        )
        (asked,) = _read(*sheet, question="What are the total assets in 2024?")
        (other,) = _read(*sheet, question="Which item is the largest?")

        self.assertEqual(_rows(asked), list(sheet[1:]))
        self.assertEqual(
            _rows(other),
            [("Cash", 10), ("Property", 50), ("Loans", 40)],
        )


class EmptyRowTests(unittest.TestCase):
    """P34: an empty row can be the end of a table, or just an empty row."""

    def test_an_empty_row_in_the_middle_of_a_table(self) -> None:
        (table,) = _read(_NAMES, *_SALES, _EMPTY, *_MORE_SALES)

        self.assertEqual(_rows(table), [*_SALES, *_MORE_SALES])
        self.assertEqual(table.locator.range_a1, "A1:B10")

    def test_a_total_row_under_the_second_part(self) -> None:
        (table,) = _read(_NAMES, *_SALES, _EMPTY, *_MORE_SALES, ("Total", 715))

        self.assertEqual(_rows(table), [*_SALES, *_MORE_SALES])

    def test_a_total_row_after_an_empty_row(self) -> None:
        table, total = _read(_NAMES, *_SALES, _EMPTY, ("Total incl. tax", 464))

        self.assertEqual(_rows(table), list(_SALES))
        self.assertFalse(total.locator.may_belong_above)

    def test_other_rows_that_go_on(self) -> None:
        for name, sheet in {
            "months": (("Month", "Sales"), ("Jan", 5), _EMPTY, ("Feb", 6)),
            "years": (("Year", "Sales"), (2024, 5), _EMPTY, (2025, 6)),
            "an empty row between all rows": (
                _NAMES,
                _EMPTY,
                _SALES[0],
                _EMPTY,
                _SALES[1],
            ),
            "new names in a wide table": (
                ("Name", "City", "Team"),
                ("Ana", "Rome", "Red"),
                (None, None, None),
                ("Bo", "Oslo", "Blue"),
            ),
        }.items():
            with self.subTest(name):
                (table,) = _read(*sheet)
                self.assertEqual(
                    _rows(table),
                    [row for row in sheet[1:] if any(row)],
                )

    def test_an_odd_cell_below_an_empty_row(self) -> None:
        """P32: one "pending" there, and the sales below the empty row didn't count."""

        days = (("Date", "Sales"), ("2025-01-05", 100), ("2025-01-06", 50))
        for name, above, below in (
            ("a word", _SALES, (("North", 130), ("South", "pending"), ("East", 45))),
            ("an error", _SALES, (("North", 130), ("South", "#DIV/0!"))),
            # These two look like names, but the table above has a North already.
            ("in the first row", _SALES, (("North", "pending"), ("South", 70))),
            ("among the dates", days[1:], (("2025-01-07", 70), ("TBD", 30))),
        ):
            with self.subTest(name):
                names = days[0] if above == days[1:] else _NAMES
                (table,) = _read(names, *above, _EMPTY, *below)

                self.assertEqual(_rows(table), [*above, *below])

    def test_an_odd_cell_in_rows_that_might_be_something_else(self) -> None:
        targets = (("Target", 500), ("Reached", "not yet"))
        years = ((2024, 5), (2025, 6))
        for name, names, above, below in (
            ("targets below regions", _NAMES, _SALES, targets),
            ("targets below years", ("Year", "Sales"), years, targets),
            # The names of a new table, or the North with an odd cell.
            ("one name", _NAMES, _SALES, (("North", "Units"), ("Laptop", 3))),
        ):
            with self.subTest(name):
                table, part = _read(names, *above, _EMPTY, *below)

                self.assertEqual(_rows(table), list(above))
                self.assertTrue(part.locator.may_belong_above)

    def test_two_tables_next_to_each_other(self) -> None:
        sales, units = _read(
            ("Region", "Sales", None, "Product", "Units"),
            ("North", 100, None, "Laptop", 3),
            (None, None, None, None, None),
            ("North", 130, None, "Laptop", 2),
        )

        self.assertEqual(_rows(sales), [("North", 100), ("North", 130)])
        self.assertEqual(_rows(units), [("Laptop", 3), ("Laptop", 2)])

    def test_rows_that_might_be_something_else(self) -> None:
        """The user hears about these, because they change the total."""

        table, targets = _read(_NAMES, *_SALES, _EMPTY, ("Target", 500), ("Growth", 12))

        self.assertEqual(_rows(table), list(_SALES))
        self.assertTrue(targets.locator.may_belong_above)

    def test_other_cells_below_a_table(self) -> None:
        for name, below in {
            "a note": (("Checked by Bo", None),),
            "a table with its own names": (("Product", "Units"), ("Laptop", 3)),
            "a sum on its own": ((None, 464),),
        }.items():
            with self.subTest(name):
                table, other = _read(_NAMES, *_SALES, _EMPTY, *below)
                self.assertEqual(_rows(table), list(_SALES))
                self.assertFalse(other.locator.may_belong_above)

    def test_a_sheet_with_very_many_empty_rows(self) -> None:
        """Each row was a table of its own, and there is a limit to those."""

        rows = [row for number in range(60) for row in (("North", number), _EMPTY)]
        (table,) = _read(_NAMES, *rows)

        self.assertEqual(len(_rows(table)), 60)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
