"""One sentence above the table, such as "South has the highest total sales: 140."

This is P21 in docs/known-problems.md. Every answer was only a table.

Each case here is a small sheet, the plan that an AI would make for the question, and
the sentence. The real backend checks the plan, calculates it and saves the result. No
AI and no database are needed. `WholeAnswerPathTests` in
tests/test_data_analysis_answer_path.py asks whole questions.
"""

from __future__ import annotations

import json
import re
import unittest
from collections.abc import Sequence
from string import ascii_uppercase
from typing import Any
from unittest.mock import patch

from scripts.data_analysis_agent.runtime.execution import (
    NativeExecutionService,
    idempotency,
    publication,
)
from scripts.data_analysis_agent.runtime.execution.idempotency import (
    dataset_content_signature,
    execution_key,
)
from scripts.data_analysis_agent.runtime.execution.inputs import ResolvedInput
from scripts.data_analysis_agent.runtime.execution.publication import ResultPublisher
from scripts.data_analysis_agent.runtime.execution.results import (
    MAX_PREVIEW_ROWS,
    ResultPreview,
)
from scripts.data_analysis_agent.runtime.models.plans import (
    AnalysisPlan,
    ApprovalPolicy,
    PlanDiagnostics,
    PlanProposal,
    build_analysis_plan,
)
from scripts.data_analysis_agent.runtime.planning.service import _draft
from scripts.data_analysis_agent.runtime.planning.validation import (
    AnalysisPlanValidator,
)
from scripts.data_analysis_agent.runtime.repositories.executions import (
    InMemoryExecutionRepository,
)
from tests.test_data_analysis_odd_cells import _prepare, _Prepared
from tests.test_data_analysis_phase9_durability import RecordingBlobStore
from tests.test_data_analysis_phase9_execution import ENGINE_READY, _run_state
from tests.whole_backend import sentence_of


# --------------------------------------------------------- the plan that an AI makes


def _column(label: str, data_type: str, unit: str | None = None) -> dict[str, Any]:
    key = re.sub(r"\W+", "_", label.casefold()).strip("_")
    return {"key": key, "label": label, "data_type": data_type, "unit": unit}


def _metric(
    function: str,
    column: str,
    label: str,
    data_type: str = "integer",
    unit: str | None = None,
) -> dict[str, Any]:
    return {
        "input_column_key": column,
        "function": function,
        "output_column": _column(label, data_type, unit),
    }


_TOTAL_SALES = _metric("sum", "Sales", "Total sales")
_TOTAL_COST = _metric("sum", "Cost", "Total cost")


def _aggregate(*metrics: dict[str, Any], per: Sequence[str] = ()) -> dict[str, Any]:
    return {"kind": "aggregate", "group_by": per, "metrics": metrics}


def _by(column: str, direction: str = "descending") -> dict[str, str]:
    return {"column_key": column, "direction": direction}


def _top(limit: int, *order: dict[str, str], **options: Any) -> dict[str, Any]:
    return {"kind": "top_rows", "order_by": order, "limit": limit, **options}


def _sort(*keys: dict[str, str]) -> dict[str, Any]:
    return {"kind": "sort_rows", "keys": keys}


def _select(*columns: str) -> dict[str, Any]:
    return {"kind": "select_columns", "column_keys": columns}


def _ref(column: str) -> dict[str, Any]:
    return {"kind": "column_ref", "column_key": column}


def _number(value: float, data_type: str = "integer") -> dict[str, Any]:
    return {"kind": "literal", "value": value, "data_type": data_type}


def _where(column: str, operator: str, value: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "filter_rows",
        "predicate": {
            "kind": "compare",
            "operator": operator,
            "left": _ref(column),
            "right": value,
        },
    }


def _derive(column: dict[str, Any], expression: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "derive_column",
        "output_column": column,
        "expression": expression,
    }


def _calculate(operator: str, left: Any, right: Any) -> dict[str, Any]:
    return {
        "kind": "binary",
        "operator": operator,
        "left": _ref(left) if isinstance(left, str) else left,
        "right": _ref(right) if isinstance(right, str) else right,
        **({"zero_division": "null"} if operator == "safe_divide" else {}),
    }


def _month(
    label: str = "Month",
    data_type: str = "period",
    granularity: str = "month",
) -> dict[str, Any]:
    return _derive(
        _column(label, data_type),
        {
            "kind": "date_trunc",
            "granularity": granularity,
            "expression": _ref("Day"),
        },
    )


# ------------------------------------------------------------------------- the sheets


# 45672 is 15 January 2025: a sheet stores a day as a number.
_ORDERS = _prepare(
    ("Order", "Region", "Product", "Day", "Member", "Sales", "Cost"),
    ("A-17", "South", "Laptop", 45672, "Yes", 90, 60),
    ("B-4", "North", "Laptop", 45677, "No", 130, 100),
    ("C-9", "South", "Phone", 45691, "Yes", 50, 20),
    ("D-2", "East", "Phone", 45698, "No", 90, 70),
    ("E-5", "West", "Tablet", 45717, "Yes", 70, 50),
    dates=("Day",),
)


def _regions(*sales: tuple[str | None, Any]) -> _Prepared:
    return _prepare(("Region", "Sales"), *sales)


class SentenceTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.store = RecordingBlobStore()
        self.repository = InMemoryExecutionRepository()

    def plan(
        self,
        sheet: _Prepared,
        *steps: dict[str, Any],
        run_id: str | None = None,
    ) -> AnalysisPlan:
        """Complete and check a plan the way the backend does it.

        A step continues with the result of the one before it, unless it says
        otherwise.
        """

        (dataset,) = sheet.context.input_datasets
        aliases = [dataset.alias, *(f"result_{index}" for index in range(len(steps)))]

        def complete(index: int, step: dict[str, Any]) -> dict[str, Any]:
            if step["kind"] != "join":
                step = {"input_alias": aliases[index], **step}
            return {
                "step_id": f"step_{index}",
                "executor": "native",
                "output_alias": aliases[index + 1],
                # The backend replaces this one, except for a pivot.
                "expected_schema": [_column("Any", "string")],
                **step,
            }

        proposal = PlanProposal.model_validate(
            {
                "intent": "What the question asks for.",
                "steps": [complete(*item) for item in enumerate(steps)],
            }
        )
        draft = _draft(sheet.context, proposal)
        report = AnalysisPlanValidator().validate(draft=draft, context=sheet.context)
        self.assertTrue(report.valid, report.errors)
        if run_id is not None:
            draft = draft.model_copy(update={"run_id": run_id})
        return build_analysis_plan(
            draft=draft,
            user_id="user-1",
            workspace_id="workspace-1",
            revision=1,
            approval_policy=ApprovalPolicy(
                plan_approval_required=False,
                final_patch_approval_required=False,
                auto_execute_read_only=True,
            ),
            diagnostics=PlanDiagnostics(generation_attempt=1, repair_count=0),
            model="test-planner",
        )

    async def calculate(self, sheet: _Prepared, plan: AnalysisPlan, **options: Any):
        class Sheet:
            async def resolve(self, *, user_id, workspace_id, datasets):
                return tuple(
                    ResolvedInput(
                        alias=dataset.alias,
                        dataset_id=dataset.dataset_id,
                        content_signature=dataset_content_signature(dataset),
                        columns=dataset.columns,
                        rows=sheet.rows,
                        odd_columns=sheet.odd_columns,
                    )
                    for dataset in datasets
                )

        service = NativeExecutionService(
            resolver=Sheet(),
            publisher=ResultPublisher(repository=self.repository, store=self.store),
            capabilities=ENGINE_READY,
        )
        outcome = await service.execute(plan=plan, run=_run_state(plan), **options)
        self.assertTrue(outcome.succeeded, outcome.failure_message)
        return outcome

    def saved(self) -> dict[str, Any]:
        """Return the newest file that the page reads."""

        *_, name = (key for key in self.store.objects if key.endswith("preview.json"))
        return json.loads(self.store.objects[name])

    async def sentence(self, sheet: _Prepared, *steps: dict[str, Any]) -> str:
        self.setUp()
        await self.calculate(sheet, self.plan(sheet, *steps))
        return sentence_of(self.saved())

    async def check(self, *cases: tuple[Any, ...]) -> None:
        """Each case has a sheet, the steps of the plan, and the sentence."""

        for sheet, *steps, sentence in cases:
            with self.subTest(sentence, steps=[step["kind"] for step in steps]):
                self.assertEqual(await self.sentence(sheet, *steps), sentence)


class OneRowTests(SentenceTestCase):
    async def test_one_number(self) -> None:
        orders = _metric("count", "Order", "Number of orders")
        average = _metric("mean", "Sales", "Average sales", "decimal")
        await self.check(
            (_ORDERS, _aggregate(_TOTAL_SALES), "Total sales: 430."),
            (_ORDERS, _aggregate(orders), "Number of orders: 5."),
            (_ORDERS, _aggregate(average), "Average sales: 86."),
            (
                _regions(("North", 1_200_000), ("South", 34_567.5)),
                _aggregate(_metric("sum", "Sales", "Total sales", "decimal")),
                "Total sales: 1,234,567.5.",
            ),
        )

    async def test_several_numbers(self) -> None:
        profit = _derive(
            _column("Profit", "integer"),
            _calculate("subtract", "Total sales", "Total cost"),
        )
        both = _aggregate(_TOTAL_SALES, _TOTAL_COST)
        await self.check(
            (_ORDERS, both, "Total sales: 430 and total cost: 300."),
            # The question asks for the profit, and the other two only lead to it.
            (_ORDERS, both, profit, "Profit: 130."),
        )

    async def test_one_group(self) -> None:
        only_south = _regions(("South", 90), ("South", 50))
        per_region = _aggregate(_TOTAL_SALES, per=["Region"])
        await self.check(
            (only_south, per_region, "Total sales for South: 140."),
            # South isn't the highest of anything, because there is nothing else.
            (
                only_south,
                per_region,
                _top(1, _by("Total sales")),
                "Total sales for South: 140.",
            ),
            (
                _ORDERS,
                _aggregate(_TOTAL_SALES, _TOTAL_COST, per=["Region"]),
                _where("Region", "equal", _number("South", "string")),
                "For South, total sales: 140 and total cost: 80.",
            ),
            (
                _ORDERS,
                _month(),
                _aggregate(_TOTAL_SALES, per=["Month"]),
                _top(1, _by("Month")),
                "Total sales for Mar 2025: 70.",
            ),
        )

    async def test_a_single_cell(self) -> None:
        one_order = _where("Order", "equal", _number("B-4", "string"))
        await self.check(
            (_ORDERS, one_order, _select("Sales"), "Sales: 130."),
            (_ORDERS, one_order, _select("Region"), "Region: North."),
            (
                _ORDERS,
                _aggregate(_TOTAL_SALES, per=["Region"]),
                _top(1, _by("Total sales")),
                _select("Region"),
                "Region: South.",
            ),
        )

    async def test_an_empty_cell_says_nothing(self) -> None:
        nobody = _where("Region", "equal", _number("Centre", "string"))
        await self.check((_ORDERS, nobody, _aggregate(_TOTAL_SALES), ""))


class HighestAndLowestTests(SentenceTestCase):
    async def test_totals_per_group(self) -> None:
        for name, more in (
            ("in the order of the table", ()),
            ("sorted by the total", (_sort(_by("Total sales")),)),
            ("sorted by the name", (_sort(_by("Region", "ascending")),)),
            ("only the best one", (_top(1, _by("Total sales")),)),
        ):
            with self.subTest(name):
                self.assertEqual(
                    await self.sentence(
                        _ORDERS,
                        _aggregate(_TOTAL_SALES, per=["Region"]),
                        *more,
                    ),
                    "South has the highest total sales: 140.",
                )

    async def test_the_lowest(self) -> None:
        per_region = _aggregate(_TOTAL_SALES, per=["Region"])
        upwards = _by("Total sales", "ascending")
        lowest = "West has the lowest total sales: 70."
        await self.check(
            (_ORDERS, per_region, _sort(upwards), lowest),
            (_ORDERS, per_region, _top(1, upwards), lowest),
            # The last one from high to low is the lowest one too.
            (_ORDERS, per_region, _top(1, _by("Total sales"), take="last"), lowest),
        )

    async def test_the_words_for_other_numbers(self) -> None:
        count = _metric("count", "Order", "Number of orders")
        average = _metric("mean", "Sales", "Average sales", "decimal")
        await self.check(
            (
                _ORDERS,
                _aggregate(count, per=["Region"]),
                "South has the highest number of orders: 2.",
            ),
            (
                _ORDERS,
                _aggregate(average, per=["Region"]),
                "North has the highest average sales: 130.",
            ),
        )

    async def test_sales_per_month(self) -> None:
        per_month = _aggregate(_TOTAL_SALES, per=["Month"])
        await self.check(
            (
                _ORDERS,
                _month(),
                per_month,
                _sort(_by("Month", "ascending")),
                "Jan 2025 has the highest total sales: 220.",
            ),
            (
                _ORDERS,
                _month(granularity="quarter"),
                per_month,
                "Total sales for 2025 Q1: 430.",
            ),
            # January isn't in this table, so this is no claim about the whole year.
            (
                _ORDERS,
                _month(),
                per_month,
                _top(2, _by("Month")),
                "Of these 2 rows, Feb 2025 has the highest total sales: 140.",
            ),
        )

    async def test_a_date_that_stands_for_a_month(self) -> None:
        """The table shows January as its first day, which didn't sell all of this."""

        await self.check(
            *(
                (
                    _ORDERS,
                    _month("When", "date", granularity),
                    _aggregate(_TOTAL_SALES, per=["When"]),
                    f"The {granularity} of {day} has the highest total sales: {total}.",
                )
                for granularity, day, total in (
                    ("month", "Jan 1, 2025", 220),
                    ("week", "Jan 20, 2025", 130),
                )
            ),
            (
                _ORDERS,
                _month("When", "date", "day"),
                _aggregate(_TOTAL_SALES, per=["When"]),
                "Jan 20, 2025 has the highest total sales: 130.",
            ),
            (
                _ORDERS,
                _month("When", "date"),
                _aggregate(_TOTAL_SALES, per=["When"]),
                _top(2, _by("Total sales")),
                "The top 2 by total sales: the month of Jan 1, 2025 (220) and the "
                "month of Feb 1, 2025 (140).",
            ),
        )

    async def test_percentages_and_currencies(self) -> None:
        margin = _derive(
            _column("Profit margin", "percentage", "percent"),
            _calculate(
                "multiply",
                _calculate(
                    "safe_divide",
                    _calculate("subtract", "Total sales", "Total cost"),
                    "Total sales",
                ),
                _number(100, "percentage") | {"unit": "percent"},
            ),
        )
        growth = _prepare(("Region", "Growth"), ("North", "12.5%"), ("South", "7%"))
        dollars = _regions(("North", "$1,200"), ("South", "$950.50"))
        await self.check(
            (
                _ORDERS,
                _aggregate(_TOTAL_SALES, _TOTAL_COST, per=["Region"]),
                margin,
                "South has the highest profit margin: 42.857143%.",
            ),
            (
                growth,
                _aggregate(
                    _metric("mean", "Growth", "Average growth", "percentage", "percent")
                ),
                "Average growth: 9.75%.",
            ),
            (
                dollars,
                _aggregate(
                    _metric("sum", "Sales", "Total sales", "currency", "USD"),
                    per=["Region"],
                ),
                "North has the highest total sales (USD): 1,200.00.",
            ),
        )

    async def test_the_number_that_the_question_is_about(self) -> None:
        both = _aggregate(_TOTAL_SALES, _TOTAL_COST, per=["Region"])
        profit = _derive(
            _column("Profit", "integer"),
            _calculate("subtract", "Total sales", "Total cost"),
        )
        await self.check(
            (_ORDERS, both, "South has the highest total sales: 140."),
            (
                _ORDERS,
                both,
                _sort(_by("Total cost")),
                "North has the highest total cost: 100.",
            ),
            (_ORDERS, both, profit, "South has the highest profit: 60."),
        )

    async def test_a_part_of_the_groups(self) -> None:
        await self.check(
            (
                _ORDERS,
                _aggregate(_TOTAL_SALES, per=["Region"]),
                _where("Total sales", "greater_than", _number(80)),
                "Of these 3 rows, South has the highest total sales: 140.",
            ),
            # Only the first order of each region.
            (
                _ORDERS,
                {"kind": "deduplicate", "key_columns": ["Region"]},
                _sort(_by("Sales")),
                "Of these 4 rows, B-4 has the highest sales: 130.",
            ),
        )

    async def test_columns_with_new_names(self) -> None:
        def rename(**names: str) -> dict[str, Any]:
            return {
                "kind": "rename_columns",
                "renames": [
                    {
                        "source_key": old.replace("_", " "),
                        "output_key": new.casefold(),
                        "output_label": new,
                    }
                    for old, new in names.items()
                ],
            }

        await self.check(
            (
                _ORDERS,
                _aggregate(_TOTAL_SALES, per=["Region"]),
                rename(Region="Area", Total_sales="Revenue"),
                _sort(_by("Revenue", "ascending")),
                "West has the lowest revenue: 70.",
            ),
        )

    async def test_filled_cells(self) -> None:
        def fill(column: str, value: Any) -> dict[str, Any]:
            rule = {"column_key": column, "strategy": "constant", "value": value}
            return {"kind": "fill_missing", "rules": [rule]}

        sheet = _regions(("South", 90), ("North", None), (None, 120))
        per_region = _aggregate(_TOTAL_SALES, per=["Region"])
        lowest = _sort(_by("Total sales", "ascending"))
        await self.check(
            (
                sheet,
                per_region,
                fill("Total sales", 0),
                lowest,
                "North has the lowest total sales: 0.",
            ),
            # This name isn't in the sheet, so another region could have it too.
            (
                sheet,
                per_region,
                fill("Region", "Unknown"),
                "Highest total sales: 120.",
            ),
        )

    async def test_a_column_per_product(self) -> None:
        (source,) = _ORDERS.context.input_datasets
        products = ("Laptop", "Phone")
        per_product = {
            "kind": "pivot",
            "index_columns": ["Region"],
            "pivot_column": "Product",
            "value_column": "Sales",
            "aggregation": "sum",
            "category_policy": {"mode": "explicit", "values": products},
            "expected_schema": [
                source.columns[1].model_dump(),
                *(_column(name, "integer") | {"key": name} for name in products),
            ],
        }
        await self.check(
            # "South has the highest Phone: 50" isn't a sentence. The West only sold a
            # tablet.
            (_ORDERS, per_product, "The table has 3 rows."),
            (
                _ORDERS,
                per_product,
                _derive(
                    _column("Difference", "integer"),
                    _calculate("subtract", "Laptop", "Phone"),
                ),
                "South has the highest difference: 40.",
            ),
        )

    async def test_two_months_side_by_side(self) -> None:
        sheet = _prepare(
            ("Region", "Month", "Sales"),
            ("South", "Jan 2025", 90),
            ("North", "Jan 2025", 130),
            ("East", "Jan 2025", 50),
            # West has no sales in February.
            ("West", "Jan 2025", 200),
            ("South", "Feb 2025", 100),
            ("North", "Feb 2025", 110),
            ("East", "Feb 2025", 70),
        )
        (source,) = sheet.context.input_datasets

        def total(name: str, month: str) -> tuple[dict[str, Any], ...]:
            return (
                _where("Month", "equal", _number(month, "period"))
                | {"input_alias": source.alias},
                _aggregate(_metric("sum", "Sales", name), per=["Region"]),
            )

        def compare(how: str) -> tuple[dict[str, Any], ...]:
            region = {"left_column_key": "Region", "right_column_key": "Region"}
            return (
                *total("January", "2025-01"),
                *total("February", "2025-02"),
                {
                    "kind": "join",
                    "left_alias": "result_1",
                    "right_alias": "result_3",
                    "join_type": how,
                    "keys": [region],
                    "expected_cardinality": "one_to_one",
                },
                _derive(
                    _column("Change", "integer"),
                    _calculate("subtract", "February", "January"),
                ),
            )

        await self.check(
            (sheet, *compare("left"), "East has the highest change: 20."),
            (sheet, *compare("full"), "East has the highest change: 20."),
            # This table leaves West out.
            (
                sheet,
                *compare("inner"),
                "Of these 3 rows, East has the highest change: 20.",
            ),
        )


class TieTests(SentenceTestCase):
    per_region = _aggregate(_TOTAL_SALES, per=["Region"])

    async def test_equal_winners(self) -> None:
        two = _regions(("South", 140), ("North", 130), ("East", 140), ("West", 90))
        four = _regions(
            ("A", 140), ("B", 140), ("C", 140), ("D", 140), ("E", 90)
        )
        both = "East and South have the highest total sales: 140 each."
        await self.check(
            (two, self.per_region, both),
            (two, self.per_region, _top(1, _by("Total sales")), both),
            (four, self.per_region, "Highest total sales: 140, in 4 rows."),
        )

    async def test_everyone_is_equal(self) -> None:
        names = ("South", "North", "East", "West")
        for count, sentence in (
            (2, "North and South have the same total sales: 140."),
            (4, "All 4 rows have the same total sales: 140."),
        ):
            sheet = _regions(*((name, 140) for name in names[:count]))
            await self.check(
                (sheet, self.per_region, sentence),
                (sheet, self.per_region, _top(count, _by("Total sales")), sentence),
            )
        same = _prepare(("Sales", "Cost"), (140, 90), (140, 80))
        await self.check(
            (same, _sort(_by("Sales")), "Both rows have the same sales: 140."),
        )

    async def test_totals_that_look_the_same_are_equal(self) -> None:
        """0.1 + 0.2 isn't exactly 0.3 for a computer."""

        await self.check(
            (
                _regions(("North", 0.1), ("North", 0.2), ("South", 0.3), ("West", 0.2)),
                _aggregate(
                    _metric("sum", "Sales", "Total sales", "decimal"),
                    per=["Region"],
                ),
                "North and South have the highest total sales: 0.3 each.",
            ),
        )

    async def test_an_equal_one_that_was_left_out(self) -> None:
        """The table doesn't show every winner, so the sentence can't name just one."""

        orders = _prepare(
            ("Order", "Sales", "Cost"),
            ("A-17", 130, 60),
            ("B-4", 130, 50),
            ("C-9", 130, 70),
            ("D-2", 90, 20),
        )
        cheapest_first = (_by("Sales"), _by("Cost", "ascending"))
        await self.check(
            (orders, _top(2, _by("Sales")), "Highest sales: 130."),
            (orders, _top(1, *cheapest_first), "Highest sales: 130."),
            # Here the second column decides nothing.
            (_ORDERS, _top(1, *cheapest_first), "B-4 has the highest sales: 130."),
        )


class RankingTests(SentenceTestCase):
    async def test_the_top_3(self) -> None:
        per_region = _aggregate(_TOTAL_SALES, per=["Region"])
        await self.check(
            (
                _ORDERS,
                per_region,
                _top(3, _by("Total sales")),
                "The top 3 by total sales: South (140), North (130) and East (90).",
            ),
            (
                _ORDERS,
                per_region,
                _top(2, _by("Total sales", "ascending")),
                "The lowest 2 by total sales: West (70) and East (90).",
            ),
            (
                _ORDERS,
                _top(3, _by("Sales")),
                "The top 3 by sales: B-4 (130), A-17 (90) and D-2 (90).",
            ),
            # From low to high, and the best ones are at the end.
            (
                _ORDERS,
                _top(2, _by("Sales", "ascending"), take="last"),
                "The top 2 by sales: B-4 (130) and D-2 (90).",
            ),
            # The table is sorted by name, and it is still about the sales.
            (
                _ORDERS,
                per_region,
                _top(2, _by("Total sales")),
                _sort(_by("Region", "ascending")),
                "The top 2 by total sales: South (140) and North (130).",
            ),
        )

    async def test_there_are_fewer_than_the_question_asks_for(self) -> None:
        await self.check(
            (
                _regions(("South", 140), ("North", 130)),
                _aggregate(_TOTAL_SALES, per=["Region"]),
                _top(3, _by("Total sales")),
                "The top 2 by total sales: South (140) and North (130).",
            ),
        )

    async def test_a_long_ranking_names_the_first_one(self) -> None:
        await self.check(
            (_ORDERS, _top(4, _by("Sales")), "B-4 has the highest sales: 130."),
        )

    async def test_the_best_one_of_each_group(self) -> None:
        await self.check(
            (
                _ORDERS,
                _top(1, _by("Sales"), group_by=["Region"]),
                "B-4 has the highest sales: 130.",
            ),
        )

    async def test_the_latest_ones(self) -> None:
        await self.check(
            (_ORDERS, _top(1, _by("Day")), "E-5 has the latest day: Mar 1, 2025."),
            (
                _ORDERS,
                _top(2, _by("Day", "ascending")),
                "The earliest 2 by day: A-17 (Jan 15, 2025) and B-4 (Jan 20, 2025).",
            ),
        )

    async def test_a_ranking_of_a_ranking(self) -> None:
        """D-2 has the highest sales of the 3 latest orders, but not of all orders."""

        await self.check(
            (
                _ORDERS,
                _top(3, _by("Day")),
                _top(1, _by("Sales")),
                "Sales for D-2: 90.",
            ),
            (
                _ORDERS,
                _top(2, _by("Day")),
                _sort(_by("Sales")),
                "The latest 2 by day: E-5 (Mar 1, 2025) and D-2 (Feb 10, 2025).",
            ),
            (
                _ORDERS,
                _top(3),
                _sort(_by("Sales")),
                "Of these 3 rows, B-4 has the highest sales: 130.",
            ),
        )


class NameTests(SentenceTestCase):
    """A sentence only names a row if there is no doubt which one it means."""

    async def test_a_name_that_more_rows_have(self) -> None:
        sheet = _regions(("South", 90), ("North", 130), ("South", 50), ("North", 130))
        await self.check(
            (sheet, _top(1, _by("Sales", "ascending")), "Lowest sales: 50."),
            (sheet, _top(1, _by("Sales")), "Highest sales: 130, in 2 rows."),
        )

    async def test_the_name_of_a_row_in_the_sheet(self) -> None:
        by_salary = _top(1, _by("Salary"))
        await self.check(
            (
                _prepare(
                    ("City", "Employee name", "Salary"),
                    ("Rome", "Ana", 10),
                    ("Oslo", "Bo", 20),
                ),
                by_salary,
                "Bo has the highest salary: 20.",
            ),
            (
                _prepare(("Room", "Salary"), (101, 10), (102, 20)),
                by_salary,
                "Room 102 has the highest salary: 20.",
            ),
            # Nobody calls a row by its age, or by a comment about it.
            (
                _prepare(("Age", "Salary"), (30, 10), (31, 20)),
                by_salary,
                "Highest salary: 20.",
            ),
            (
                _prepare(("Comment", "Salary"), ("new", 10), ("left", 20)),
                by_salary,
                "Highest salary: 20.",
            ),
        )

    async def test_a_number_that_is_only_a_name(self) -> None:
        """ID 9 isn't the highest of anything."""

        sheet = _prepare(("ID", "Region"), (7, "North"), (9, "South"))
        await self.check(
            (sheet, _sort(_by("ID")), "The table has 2 rows."),
            (sheet, _top(1, _by("ID")), ""),
        )

    async def test_an_empty_label(self) -> None:
        per_region = _aggregate(_TOTAL_SALES, per=["Region"])
        sheet = _regions(("South", 90), (None, 130), ("North", 50), ("South", 10))
        best = _top(1, _by("Total sales"))
        await self.check(
            (
                sheet,
                per_region,
                "Rows with no region have the highest total sales: 130.",
            ),
            (
                sheet,
                per_region,
                best,
                "Rows with no region have the highest total sales: 130.",
            ),
            (
                sheet,
                per_region,
                _top(2, _by("Total sales")),
                "The top 2 by total sales: rows with no region (130) and South (100).",
            ),
            (
                _regions((None, 130), (None, 10)),
                per_region,
                "Total sales for rows with no region: 140.",
            ),
        )

    async def test_a_name_that_is_a_number_or_a_day(self) -> None:
        def per(column: str) -> dict[str, Any]:
            return _aggregate(_TOTAL_SALES, per=[column])

        years = _prepare(("Year", "Sales"), (2023, 90), (2024, 130))
        rooms = _prepare(("Room", "Sales"), (2, 90), ("14a", 130))
        months = _prepare(("Month", "Sales"), ("January", 50), ("February", 90))
        first_days = _prepare(
            ("Month", "Sales"),
            (45658, 50),
            (45689, 90),
            dates=("Month",),
        )
        weekday = _derive(
            _column("Weekday", "integer"),
            {"kind": "date_part", "part": "weekday", "expression": _ref("Day")},
        )
        await self.check(
            (years, per("Year"), "Year 2024 has the highest total sales: 130."),
            (rooms, per("Room"), "Room 14a has the highest total sales: 130."),
            (_ORDERS, per("Day"), "Jan 20, 2025 has the highest total sales: 130."),
            (months, per("Month"), "February has the highest total sales: 90."),
            # The table writes this month as a day, and it isn't about one day.
            (
                first_days,
                per("Month"),
                "The month of Feb 1, 2025 has the highest total sales: 90.",
            ),
            (
                _ORDERS,
                weekday,
                per("Weekday"),
                "Weekday 1 (1 = Monday) has the highest total sales: 270.",
            ),
            (
                _ORDERS,
                per("Member"),
                "Rows where Member is false have the highest total sales: 220.",
            ),
        )

    async def test_more_than_one_group_column(self) -> None:
        await self.check(
            (
                _ORDERS,
                _aggregate(_TOTAL_SALES, per=["Region", "Product"]),
                "North / Laptop has the highest total sales: 130.",
            ),
            # Too long for a short sentence.
            (
                _ORDERS,
                _aggregate(_TOTAL_SALES, per=["Region", "Product", "Day"]),
                "Highest total sales: 130.",
            ),
            # Without the region, nobody can see which row it is.
            (
                _ORDERS,
                _aggregate(_TOTAL_SALES, per=["Region", "Product"]),
                _select("Product", "Total sales"),
                "Highest total sales: 130.",
            ),
        )

    async def test_a_space_that_nobody_sees(self) -> None:
        """Otherwise the North would only have 130 here, and nobody could see why."""

        await self.check(
            (
                _regions(("North", 130), ("North ", 20), ("South", 90)),
                _aggregate(_TOTAL_SALES, per=["Region"]),
                "North has the highest total sales: 150.",
            ),
            (
                _regions((" ", 130), (None, 20), ("South", 90)),
                _aggregate(_TOTAL_SALES, per=["Region"]),
                "Rows with no region have the highest total sales: 150.",
            ),
        )

    async def test_a_very_long_name(self) -> None:
        await self.check(
            (
                _regions(("Long " * 20, 140), ("North", 130)),
                _aggregate(_TOTAL_SALES, per=["Region"]),
                "Highest total sales: 140.",
            ),
        )


class LabelTests(SentenceTestCase):
    """The sentence uses the column names that people see."""

    async def _sentences(self, sentences: dict[str, str], **options: Any) -> None:
        """Give the total of the sales each of these labels."""

        for label, sentence in sentences.items():
            total = _metric("sum", "Sales", label)
            total["output_column"]["key"] = "total"
            with self.subTest(label):
                self.assertEqual(
                    await self.sentence(_ORDERS, _aggregate(total, **options)),
                    sentence,
                )

    async def test_every_kind_of_label(self) -> None:
        await self._sentences(
            {
                "Total Sales": "South has the highest total sales: 140.",
                "Number Of Sales": "South has the highest number of sales: 140.",
                "Sales After Rent": "South has the highest sales after rent: 140.",
                "Profit Margin (%)": "South has the highest profit margin (%): 140.",
                # A name can't be written small, so the label stays as it is.
                "Sales In Paris": "South has the highest Sales In Paris: 140.",
                "Q1 Sales": "South has the highest Q1 Sales: 140.",
                "Total VAT": "South has the highest total VAT: 140.",
                "iPhone sales": "South has the highest iPhone sales: 140.",
                "Umsatz": "South has the highest Umsatz: 140.",
                "Total sales:": "South has the highest total sales: 140.",
                "Sales 2024": "South has the highest sales 2024: 140.",
            },
            per=["Region"],
        )

    async def test_a_label_that_doesnt_fit_in_a_sentence(self) -> None:
        long = "Total sales of all of the regions in Europe"
        odd = ("How happy are you?", "2024", "Jan 2025", "Column 2", long)
        await self._sentences(
            {
                label: f'South has the highest value for "{label}": 140.'
                for label in odd
            }
            # A name from the backend, and one that is longer than the sentence.
            | dict.fromkeys(("c_0001", long * 2), "The table has 4 rows."),
            per=["Region"],
        )

    async def test_a_label_that_says_highest_or_lowest(self) -> None:
        def per_region(function: str, label: str) -> dict[str, Any]:
            return _aggregate(_metric(function, "Sales", label), per=["Region"])

        lowest = per_region("min", "Lowest sale")
        await self.check(
            (
                _ORDERS,
                per_region("max", "Highest sale"),
                "North has the highest sale: 130.",
            ),
            (
                _ORDERS,
                per_region("max", "Largest order"),
                "North has the largest order: 130.",
            ),
            (_ORDERS, lowest, "South has the lowest sale: 50."),
            (
                _ORDERS,
                per_region("min", "Min. sales"),
                "South has the lowest sales: 50.",
            ),
            (
                _ORDERS,
                lowest,
                _top(1, _by("Lowest sale")),
                'North has the highest value for "Lowest sale": 130.',
            ),
            (
                _ORDERS,
                _aggregate(_metric("max", "Sales", "Highest sale")),
                "Highest sale: 130.",
            ),
        )

    async def test_a_label_at_the_start(self) -> None:
        await self._sentences(
            {
                "total sales": "Total sales: 430.",
                "iPhone sales": "iPhone sales: 430.",
                "Total  Sales :": "Total sales: 430.",
                "2024": '"2024": 430.',
            }
        )

    async def test_the_unit_of_a_number(self) -> None:
        """It is in the heading of the column too. "Europe" doesn't say "EUR"."""

        euros = _regions(("North", "€1,200"), ("South", "€950.50"))
        for label, words in {
            "Sales in Europe": "Sales in Europe (EUR)",
            "Sales (EUR)": "sales (EUR)",
            "EUR sales": "EUR sales",
        }.items():
            total = _metric("sum", "Sales", label, "currency", "EUR")
            await self.check(
                (
                    euros,
                    _aggregate(total, per=["Region"]),
                    f"North has the highest {words}: 1,200.00.",
                ),
            )

    async def test_two_columns_with_the_same_name(self) -> None:
        """Nobody could tell which one the sentence means."""

        await self.check(
            (
                _ORDERS,
                _aggregate(
                    _TOTAL_SALES,
                    _metric("sum", "Cost", "Total sales")
                    | {
                        "output_column": _column("Total sales", "integer")
                        | {"key": "second"}
                    },
                    per=["Region"],
                ),
                "The table has 4 rows.",
            ),
        )


class ListTests(SentenceTestCase):
    async def test_a_plain_list(self) -> None:
        await self.check(
            (_ORDERS, _select("Order", "Sales"), "The table has 5 rows."),
            (_ORDERS, _sort(_by("Order")), "The table has 5 rows."),
            (_ORDERS, _top(2, take="last"), "The table has 2 rows."),
            (_ORDERS, _sort(_by("Sales")), "B-4 has the highest sales: 130."),
        )

    async def test_the_rows_that_match(self) -> None:
        def above(amount: int) -> dict[str, Any]:
            return _where("Sales", "greater_than", _number(amount))

        await self.check(
            (_ORDERS, above(80), "3 of 5 rows match this question."),
            (_ORDERS, above(100), "1 of 5 rows matches this question."),
            (_ORDERS, above(10), "All 5 rows match this question."),
            (
                _ORDERS,
                above(60),
                _where("Region", "equal", _number("South", "string")),
                _sort(_by("Sales")),
                _select("Order", "Sales"),
                "1 of 5 rows matches this question.",
            ),
            # The highest one of the rows that match.
            (
                _ORDERS,
                above(80),
                _top(1, _by("Sales")),
                "B-4 has the highest sales: 130.",
            ),
        )

    async def test_no_rows(self) -> None:
        """A note explains the empty table."""

        await self.check(
            (_ORDERS, _where("Sales", "greater_than", _number(1_000)), ""),
        )


class SavedSentenceTests(SentenceTestCase):
    steps = (_aggregate(_TOTAL_SALES, per=["Region"]),)

    async def test_the_highest_one_is_not_among_the_first_20_rows(self) -> None:
        stores = _prepare(
            ("Store", "Sales"),
            *((f"Store {letter}", ord(letter)) for letter in ascii_uppercase),
        )
        steps = (_aggregate(_TOTAL_SALES, per=["Store"]),)

        self.assertEqual(
            await self.sentence(stores, *steps),
            "Store Z has the highest total sales: 90.",
        )
        saved = self.saved()
        self.assertEqual(saved["preview_row_count"], MAX_PREVIEW_ROWS)
        self.assertNotIn("Store Z", json.dumps(saved["rows"]))

    async def test_a_value_keeps_its_type(self) -> None:
        """So the page writes it exactly like the table."""

        await self.sentence(_ORDERS, _month(), _aggregate(_TOTAL_SALES, per=["Month"]))

        self.assertEqual(
            self.saved()["sentence"],
            [
                {"value": "2025-01", "data_type": "period"},
                {"value": " has the highest total sales: ", "data_type": None},
                {"value": 220, "data_type": "integer"},
                {"value": ".", "data_type": None},
            ],
        )

    async def test_the_same_question_again(self) -> None:
        first = self.plan(_ORDERS, *self.steps)
        second = self.plan(
            _ORDERS,
            *self.steps,
            run_id="00000000-0000-4000-8000-000000000002",
        )
        await self.calculate(_ORDERS, first)
        uploads = self.store.upload_count

        outcome = await self.calculate(_ORDERS, second)

        self.assertTrue(outcome.cache_hit)
        self.assertEqual(self.store.upload_count, uploads)
        self.assertEqual(
            sentence_of(self.saved()),
            "South has the highest total sales: 140.",
        )

    async def test_the_database_doesnt_get_the_sentence(self) -> None:
        """It has names and amounts from the sheet. Only the page gets the file."""

        outcome = await self.calculate(_ORDERS, self.plan(_ORDERS, *self.steps))

        self.assertIn("highest", json.dumps(self.saved()))
        saved = await self.repository.get_by_id(
            user_id="user-1",
            execution_id=outcome.execution_id,
        )
        self.assertNotIn("highest", saved.model_dump_json())

    async def test_an_old_result_is_calculated_once_more(self) -> None:
        """It has no sentence, so a new question can't use it."""

        plan = self.plan(_ORDERS, *self.steps)
        with patch.object(idempotency, "EXECUTION_KEY_VERSION", "1.0"):
            old = execution_key(plan, result_alias="result_0")

        self.assertNotEqual(execution_key(plan, result_alias="result_0"), old)

    async def test_an_old_result_still_opens(self) -> None:
        await self.calculate(_ORDERS, self.plan(_ORDERS, *self.steps))
        saved = self.saved()
        saved.pop("sentence", None)

        preview = ResultPreview.model_validate(saved)

        self.assertEqual(preview.row_count, 4)
        self.assertEqual(preview.sentence, ())

    async def test_no_sentence_if_the_amounts_cant_be_compared(self) -> None:
        """Dollars and euros in one column: nobody knows which amount is higher."""

        plan = self.plan(_ORDERS, *self.steps)
        await self.calculate(_ORDERS, plan, with_sentence=False)

        self.assertEqual(self.saved()["sentence"], [])

    async def test_a_mistake_in_the_sentence_never_costs_the_table(self) -> None:
        plan = self.plan(_ORDERS, *self.steps)
        with (
            patch.object(
                publication,
                "write_sentence",
                side_effect=ValueError("South has 140"),
            ),
            self.assertLogs(publication.__name__, "WARNING") as logs,
        ):
            await self.calculate(_ORDERS, plan)

        self.assertEqual(self.saved()["row_count"], 4)
        self.assertEqual(self.saved()["sentence"], [])
        self.assertIn("ValueError", logs.output[0])
        # The error can hold a private value.
        self.assertNotIn("South", " ".join(logs.output))


if __name__ == "__main__":
    unittest.main()
