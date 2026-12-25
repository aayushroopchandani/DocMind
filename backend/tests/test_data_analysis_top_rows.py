"""Only the rows that a question asks for, such as the 3 highest sales.

This is P37 in docs/known-problems.md. The agent sorted the rows well, but showed all
of them, because a plan had no step to keep only some.

`WholeAnswerPathTests` in tests/test_data_analysis_answer_path.py asks a whole question.
"""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from typing import Any

from scripts.data_analysis_agent.runtime.models.plans import (
    AggregateMetric,
    AggregateStep,
    PlanDataType,
    PlanExecutor,
    PlanProposal,
    PlanStep,
    SortKey,
    SortRowsStep,
    TopRowsStep,
)
from scripts.data_analysis_agent.runtime.planning.canonicalization import (
    canonicalize_proposal,
)
from scripts.data_analysis_agent.runtime.planning.planner import (
    PLANNER_SYSTEM_PROMPT,
    _planner_output_contract,
)
from scripts.data_analysis_agent.runtime.planning.service import _draft
from scripts.data_analysis_agent.runtime.planning.validation import (
    AnalysisPlanValidator,
    plan_row_counts,
)
from scripts.data_analysis_agent.runtime.services.worker import _tied_rows_note
from tests.test_data_analysis_odd_cells import _prepare
from tests.test_data_analysis_phase9_native_engine import (
    NativeEngineTestCase,
    _column,
    _estimate,
    _provenance,
)


_SCHEMA = (
    _column("region", PlanDataType.STRING),
    _column("sales", PlanDataType.DECIMAL),
    _column("order", PlanDataType.INTEGER),
)


def _by(column: str, direction: str = "descending") -> SortKey:
    return SortKey(column_key=column, direction=direction)


def _top(limit: int, *order: SortKey, **options: Any) -> TopRowsStep:
    return TopRowsStep(
        **{
            "step_id": "top",
            "executor": PlanExecutor.NATIVE,
            "input_alias": "src",
            "output_alias": "top_sales",
            "order_by": order,
            "limit": limit,
            "expected_schema": _SCHEMA,
            "estimate": _estimate(),
            "provenance": _provenance(),
            **options,
        }
    )


class TopRowsOperationTests(NativeEngineTestCase):
    rows = tuple(
        {"region": region, "sales": sales, "order": order}
        for order, (region, sales) in enumerate(
            (
                ("North", 500.0),
                ("South", 300.0),
                ("North", 500.0),
                ("East", None),
                ("South", 300.0),
                ("East", 100.0),
            ),
            start=1,
        )
    )

    def _orders(self, step: TopRowsStep) -> tuple[list[int], int]:
        """Return the rows that stay, and how many equal ones were left out."""

        result = self.run_recipe([step], _SCHEMA, self.rows, result_alias="top_sales")
        self.assertTrue(result.succeeded, result.failure_message)
        (metrics,) = result.step_metrics
        orders = [row["order"] for row in self.rows_of(result)]
        self.assertEqual(metrics.output_rows, len(orders))
        return orders, metrics.tied_rows

    def test_only_as_many_rows_as_asked(self) -> None:
        for limit, orders, tied_rows in (
            (1, [1], 1),
            (2, [1, 3], 0),
            (3, [1, 3, 2], 1),
            (99, [1, 3, 2, 5, 6], 0),
        ):
            with self.subTest(limit):
                self.assertEqual(
                    self._orders(_top(limit, _by("sales"))),
                    (orders, tied_rows),
                )

    def test_equal_winners_are_both_the_answer(self) -> None:
        self.assertEqual(
            self._orders(_top(1, _by("sales"), keep_ties=True)),
            ([1, 3], 0),
        )

    def test_a_row_without_a_value_is_not_the_lowest(self) -> None:
        for direction, orders in (("ascending", [6]), ("descending", [1])):
            with self.subTest(direction):
                self.assertEqual(
                    self._orders(_top(1, _by("sales", direction)))[0],
                    orders,
                )

    def test_a_second_column_can_decide(self) -> None:
        self.assertEqual(
            self._orders(_top(1, _by("sales"), _by("order"))),
            ([3], 0),
        )

    def test_each_group_gets_its_own(self) -> None:
        for limit, orders, tied_rows in ((1, [6, 1, 2], 2), (2, [6, 1, 3, 2, 5], 0)):
            with self.subTest(limit):
                self.assertEqual(
                    self._orders(_top(limit, _by("sales"), group_by=("region",))),
                    (orders, tied_rows),
                )

    def test_the_equal_winners_that_are_left_out(self) -> None:
        """Then the sentence above the table can't name just one of them (P21)."""

        best = _by("sales")
        for step, tied_winners in (
            (_top(1, best), 1),
            (_top(2, best), 0),
            (_top(1, best, keep_ties=True), 0),
            # Order 3 is newer than order 1, but it doesn't have higher sales.
            (_top(1, best, _by("order")), 1),
            (_top(1, best, take="last"), 0),
            (_top(1, _by("sales", "ascending"), take="last"), 1),
            (_top(1, best, group_by=("region",)), 2),
            (_top(1), 0),
        ):
            with self.subTest(step.order_by, limit=step.limit, take=step.take):
                result = self.run_recipe(
                    [step], _SCHEMA, self.rows, result_alias="top_sales"
                )
                (metrics,) = result.step_metrics
                self.assertEqual(metrics.tied_winners, tied_winners)

    def test_the_first_and_the_last_rows_of_the_sheet(self) -> None:
        for take, orders in (("first", [1, 2]), ("last", [5, 6])):
            with self.subTest(take):
                self.assertEqual(self._orders(_top(2, take=take)), (orders, 0))

    def test_the_last_ones_of_a_sorted_list(self) -> None:
        self.assertEqual(
            self._orders(_top(2, _by("sales"), take="last")),
            ([5, 6], 1),
        )

    def test_totals_that_look_the_same_are_equal(self) -> None:
        """0.1 + 0.2 isn't exactly 0.3 for a computer."""

        rows = [
            {"region": region, "sales": sales, "order": 1}
            for region, sales in (("North", 0.1), ("North", 0.2), ("South", 0.3))
        ]
        total = _column("total", PlanDataType.DECIMAL)
        per_region = AggregateStep(
            step_id="per_region",
            executor=PlanExecutor.NATIVE,
            input_alias="src",
            output_alias="per_region",
            group_by=("region",),
            metrics=(
                AggregateMetric(
                    input_column_key="sales",
                    function="sum",
                    output_column=total,
                ),
            ),
            expected_schema=(_SCHEMA[0], total),
            estimate=_estimate(),
            provenance=_provenance(),
        )
        best = _top(
            1,
            _by("total"),
            input_alias="per_region",
            keep_ties=True,
            depends_on=("per_region",),
            expected_schema=per_region.expected_schema,
        )

        result = self.run_recipe(
            [per_region, best],
            _SCHEMA,
            rows,
            result_alias="top_sales",
        )

        self.assertEqual(len(self.rows_of(result)), 2)


class PlannedTopRowsTests(unittest.TestCase):
    """What the backend adds to a top 3, and what it refuses."""

    sheet = _prepare(
        ("Region", "Sales"),
        ("North", 500),
        ("South", 300),
        ("East", 300),
        ("West", 100),
    )

    def _proposal(self, *steps: PlanStep) -> PlanProposal:
        (dataset,) = self.sheet.context.input_datasets
        aliases = [dataset.alias, *(f"result_{index}" for index in range(len(steps)))]
        return PlanProposal(
            intent="What the question asks for.",
            steps=tuple(
                step.model_copy(
                    update={
                        "step_id": f"step_{index}",
                        "input_alias": aliases[index],
                        "output_alias": aliases[index + 1],
                    }
                )
                for index, step in enumerate(steps)
            ),
        )

    def _sort(self) -> SortRowsStep:
        return SortRowsStep(
            step_id="sorted",
            executor=PlanExecutor.NATIVE,
            input_alias="src",
            output_alias="sorted",
            keys=(_by(self.sheet.key("Sales")),),
            expected_schema=_SCHEMA,
        )

    def _total(self) -> AggregateStep:
        total = _column("total", PlanDataType.INTEGER)
        return AggregateStep(
            step_id="total",
            executor=PlanExecutor.NATIVE,
            input_alias="src",
            output_alias="total",
            metrics=(
                AggregateMetric(
                    input_column_key=self.sheet.key("Sales"),
                    function="sum",
                    output_column=total,
                ),
            ),
            expected_schema=(total,),
        )

    def _planned(self, *steps: PlanStep) -> tuple[PlanStep, ...]:
        return canonicalize_proposal(self.sheet.context, self._proposal(*steps)).steps

    def test_two_winners_are_shown_but_never_added_up(self) -> None:
        by_sales = _by(self.sheet.key("Sales"))
        for steps, keep_ties in (
            ((_top(1, by_sales),), True),
            ((_top(1, by_sales), self._sort()), True),
            ((_top(1, by_sales), self._total()), False),
            ((_top(2, by_sales),), False),
            # Whatever the planner says.
            ((_top(2, by_sales, keep_ties=True),), False),
        ):
            with self.subTest([step.kind for step in steps]):
                self.assertIs(self._planned(*steps)[0].keep_ties, keep_ties)

    def test_a_sort_step_before_it_says_what_the_order_is(self) -> None:
        _, top = self._planned(self._sort(), _top(3))

        self.assertEqual(top.order_by, self._sort().keys)

    def test_the_backend_knows_how_many_rows_come_out(self) -> None:
        by_sales = _by(self.sheet.key("Sales"))
        for step, rows in (
            (_top(3, by_sales), 3),
            (_top(99, by_sales), 4),
            # Every row can be the best one of its group.
            (_top(1, by_sales, group_by=(self.sheet.key("Region"),)), 4),
        ):
            with self.subTest(step.limit):
                draft = _draft(self.sheet.context, self._proposal(step))
                self.assertEqual(plan_row_counts(draft)["result_0"], rows)

    def test_a_column_that_isnt_there_is_refused(self) -> None:
        by_sales = _by(self.sheet.key("Sales"))
        for step, allowed in (
            (_top(3, by_sales), True),
            (_top(3, _by("profit")), False),
            (_top(3, by_sales, group_by=("country",)), False),
        ):
            with self.subTest(step.order_by):
                report = AnalysisPlanValidator().validate(
                    draft=_draft(self.sheet.context, self._proposal(step)),
                    context=self.sheet.context,
                )
                self.assertEqual(not report.errors, allowed, report.errors)

    def test_the_planner_knows_the_step(self) -> None:
        contract = _planner_output_contract()
        step = contract["$defs"]["TopRowsStep"]

        self.assertIn("#/$defs/TopRowsStep", json.dumps(contract["properties"]))
        # Without an order, it would get the wrong rows and no error.
        self.assertLessEqual({"order_by", "limit"}, set(step["required"]))
        self.assertNotIn("keep_ties", step["properties"])
        self.assertIn("top_rows", PLANNER_SYSTEM_PROMPT)


class LeftOutNoteTests(unittest.TestCase):
    def test_every_way_to_say_it(self) -> None:
        for step, count, note in (
            (
                _top(3, _by("sales")),
                1,
                '1 more row has the same "Sales" as number 3 and was left out.',
            ),
            (
                _top(3, _by("sales"), _by("order")),
                2,
                '2 more rows have the same "Sales" and "Order" as number 3 and were '
                "left out.",
            ),
            (
                _top(2, _by("sales"), group_by=("region",)),
                2,
                '2 more rows have the same "Sales" as number 2 in "Region" and were '
                "left out.",
            ),
        ):
            with self.subTest(note):
                found = _tied_rows_note(SimpleNamespace(steps=(step,)), count)
                self.assertEqual((found.code, found.message), ("tied_rows", note))


if __name__ == "__main__":
    unittest.main()
