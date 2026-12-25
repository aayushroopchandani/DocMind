"""P43: a question about a sheet that was asked about before.

The page counts every change in the workbook, and loading it counts as well. So the
same sheet can come back with another number, which says nothing about its cells.
"""

from __future__ import annotations

import unittest
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from tests.test_data_analysis_answer_path import _well_behaved_model
from tests.whole_backend import Question, ask_the_backend, rows_of


_SALES = (
    ("Region", "Sales"),
    ("North", 100),
    ("South", 50),
    ("North", 30),
    ("East", 70),
)
_CORRECTED_SALES = (*_SALES[:2], ("South", 500), *_SALES[3:])
# More than the 25,000 cells that fit in a question, so the page uploads it first.
_MANY_SALES = (
    ("Region", "Product", "Sales"),
    *(
        (("North", "South", "East")[row % 3], f"Product {row % 7}", row % 11)
        for row in range(9_000)
    ),
)
_CORRECTED_MANY_SALES = (*_MANY_SALES[:-1], ("East", "Product 1", 5_000))

_FIRST = Question("Show sales by region", _SALES, workbook="small", client_revision=7)
_FIRST_BIG = Question(
    "Show sales by region",
    _MANY_SALES,
    workbook="big",
    client_revision=7,
    upload_first=True,
)

# Questions about the same workbook are asked from top to bottom.
_QUESTIONS = {
    "first": _FIRST,
    "after a reload": replace(_FIRST, client_revision=21),
    "a changed cell": replace(_FIRST, client_revision=22, sheet=_CORRECTED_SALES),
    "changed back": replace(_FIRST, client_revision=23),
    # A bold cell, a wider column and a change on another sheet all look like this.
    "only the look changed": replace(_FIRST, client_revision=24),
    "a new sheet name": replace(_FIRST, client_revision=25, worksheet_name="Orders"),
    "edit mode": replace(_FIRST, client_revision=26, mode="edit"),
    "another worksheet": replace(_FIRST, client_revision=27, worksheet_id="sheet-2"),
    "first big": _FIRST_BIG,
    "big after a reload": replace(_FIRST_BIG, client_revision=21),
    "big with a changed cell": replace(
        _FIRST_BIG,
        client_revision=22,
        sheet=_CORRECTED_MANY_SALES,
    ),
    "big changed back": replace(_FIRST_BIG, client_revision=23),
    "big in edit mode": replace(_FIRST_BIG, client_revision=24, mode="edit"),
}
# The plan for an estimate has to be approved.
_CHANGES = {
    name: replace(
        question,
        text="Give me an estimate of the sales by region",
        mode="edit",
        client_revision=21,
        approve=True,
    )
    for name, question in {"small": _FIRST, "big": _FIRST_BIG}.items()
}


def _totals(sheet: Sequence[Sequence[Any]]) -> list[list[Any]]:
    names, *rows = sheet
    region, sales = names.index("Region"), names.index("Sales")
    totals: Counter[str] = Counter()
    for row in rows:
        totals[row[region]] += row[sales]
    return [[name, totals[name]] for name in sorted(totals)]


class SameSheetTests(unittest.TestCase):
    answers: dict[str, dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.answers = ask_the_backend(_QUESTIONS, _well_behaved_model)

    def _assert_right_totals(self, *names: str) -> None:
        for name in names:
            with self.subTest(name):
                self.assertEqual(
                    rows_of(self.answers[name]),
                    _totals(_QUESTIONS[name].sheet),
                )

    def _source(self, name: str) -> dict[str, Any]:
        (source,) = self.answers[name]["plan"]["input_datasets"][0]["provenance"]
        return source

    def _saved_copy(self, name: str) -> str:
        return self._source(name)["artifact_version_id"]

    def test_the_same_sheet_is_never_refused(self) -> None:
        self._assert_right_totals(
            "first",
            "after a reload",
            "changed back",
            "only the look changed",
            "a new sheet name",
        )

    def test_a_big_sheet_is_never_refused(self) -> None:
        """It is checked twice: when it's uploaded, and with the question."""

        self._assert_right_totals("first big", "big after a reload", "big changed back")

    def test_the_saved_copy_is_used_again(self) -> None:
        for first, *others in (
            ("first", "after a reload", "changed back", "a new sheet name"),
            ("first big", "big after a reload", "big changed back"),
        ):
            for name in others:
                with self.subTest(name):
                    self.assertEqual(self._saved_copy(name), self._saved_copy(first))

    def test_a_changed_cell_gives_the_new_numbers(self) -> None:
        self._assert_right_totals("a changed cell", "big with a changed cell")
        self.assertNotEqual(
            rows_of(self.answers["a changed cell"]),
            rows_of(self.answers["first"]),
        )
        self.assertNotEqual(
            self._saved_copy("a changed cell"),
            self._saved_copy("first"),
        )

    def test_a_plan_gets_the_current_counter(self) -> None:
        """Edit mode has to notice changes made after the plan, so 7 is too old."""

        for name in ("after a reload", "edit mode", "big in edit mode"):
            with self.subTest(name):
                self._assert_right_totals(name)
                self.assertEqual(
                    self._source(name)["workbook_revision"],
                    _QUESTIONS[name].client_revision,
                )

    def test_another_worksheet_is_still_refused(self) -> None:
        self.assertEqual(
            self.answers["another worksheet"],
            {
                "refused": "409, version_id is already reserved for different "
                "content or provenance"
            },
        )


class ApprovedChangeTests(unittest.TestCase):
    """Edit mode as it will be once the page can change the sheet."""

    def test_a_change_can_be_approved_after_a_reload(self) -> None:
        answers = ask_the_backend(
            {
                "first": _FIRST,
                "small": _CHANGES["small"],
                "first big": _FIRST_BIG,
                "big": _CHANGES["big"],
            },
            _well_behaved_model,
            ANALYSIS_WORKBOOK_PATCHES_READY="1",
        )

        for name in _CHANGES:
            with self.subTest(name):
                self.assertNotIn("refused", answers[name])
                (write,) = answers[name]["plan"]["write_intents"]
                self.assertEqual(write["target"]["base_workbook_revision"], 21)
                # The page has 21 as well. With 7 in the plan, this click is refused.
                self.assertEqual(
                    answers[name]["run"]["plan_approval_status"],
                    "approved",
                )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
