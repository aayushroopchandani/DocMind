"""P45: area, pie and scatter charts and histograms under the result table.

A wrong chart is worse than none. So each type is only drawn when it fits the numbers.
When it doesn't, the chart that does fit is drawn, and a note says why: a pie of
averages becomes bars.
"""

from __future__ import annotations

import math
import time
import unittest
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import date
from typing import Any

from scripts.data_analysis_agent.runtime.execution.results.charts import (
    MAX_LINE_POINTS,
    ChartAnswer,
    ChartPoint,
    ResultChart,
    question_about_the_chart,
)
from scripts.data_analysis_agent.runtime.models.plans import PlanProposal, PlanStep
from tests.test_data_analysis_answer_path import _plan_with_steps, _well_behaved_model
from tests.test_data_analysis_charts import (
    _AVAILABLE,
    _BY_MONTH,
    _BY_REGION,
    _MANY_PRODUCTS,
    _NO_REASON,
    _SALES,
    _SHEET_FOR_THE_AI,
    _chart,
    _columns,
    _draw,
    _key_of,
    _points,
    _steps_per,
    _sum_by,
    _totals,
)
from tests.whole_backend import Question, ask_the_backend, rows_of, sentence_of

# ------------------------------------------------------------------ the notes


_NO_TOTALS = "Shown as bars: a pie needs totals or counts, which add up to a whole."
_ROWS_LEFT_OUT = (
    "Shown as bars: the table leaves rows out, so its numbers are no whole."
)
_BELOW_ZERO = "Shown as bars: a pie can't show a number below 0."
_TOO_FEW_SLICES = "Shown as bars: a pie needs at least two parts."
_ONE_NUMBER_PER_SLICE = "Shown as bars: a pie has room for one number per name."
_AREA_NEEDS_TIME = "Shown as bars: an area needs dates or numbers along the bottom."
_STACKED = "The areas lie on top of each other, so the top edge is their total."
_NOT_STACKED = (
    "Shown as lines: areas lie on top of each other. That needs parts of one total, "
    "with none missing or below 0."
)
_TWO_NUMBER_COLUMNS = "Shown as bars: a scatter chart needs two columns of numbers."
_NOTHING_TO_COUNT = "Shown as bars: a histogram counts one column of numbers."
_COULD_NOT_DRAW = "The chart couldn't be drawn. The table shows the numbers."


# ------------------------------------------------------------- the steps of a plan


_TOTAL = {"key": "total_sales", "label": "Total sales", "data_type": "decimal"}
_REGION_OF_THE_SHEET = _SHEET_FOR_THE_AI["columns"][1]
_TOTALS_BY_REGION = [_REGION_OF_THE_SHEET, _TOTAL]


def _steps(*steps: dict[str, Any]) -> tuple[PlanStep, ...]:
    """Return steps as the backend has them, each reading the result of the last."""

    plan = _plan_with_steps(*steps, sheet=_SHEET_FOR_THE_AI)
    return PlanProposal.model_validate(plan).steps


def _per_region(function: str = "sum") -> dict[str, Any]:
    """One number for each region: its total, its average or how many rows it has."""

    return {
        "kind": "aggregate",
        "group_by": [_REGION_OF_THE_SHEET["key"]],
        "metrics": [
            {
                "input_column_key": "c_0003",
                "function": function,
                "output_column": _TOTAL,
            }
        ],
        "expected_schema": _TOTALS_BY_REGION,
    }


def _only(column: str, operator: str, value: Any, kind: str) -> dict[str, Any]:
    """Keep the rows that pass, such as the ones from North."""

    return {
        "kind": "filter_rows",
        "predicate": {
            "kind": "compare",
            "operator": operator,
            "left": {"kind": "column_ref", "column_key": column},
            "right": {"kind": "literal", "value": value, "data_type": kind},
        },
        "expected_schema": _TOTALS_BY_REGION,
    }


_TOP_THREE = {
    "kind": "top_rows",
    "order_by": [{"column_key": "total_sales", "direction": "descending"}],
    "limit": 3,
    "expected_schema": _TOTALS_BY_REGION,
}
_SORTED = {
    "kind": "sort_rows",
    "keys": [{"column_key": "total_sales", "direction": "descending"}],
    "expected_schema": _TOTALS_BY_REGION,
}
_ONE_OF_EACH = {
    "kind": "deduplicate",
    "key_columns": ["total_sales"],
    "expected_schema": _TOTALS_BY_REGION,
}
_ONLY_NORTH_ROWS = _only("c_0002", "equal", "North", "string")
_ONLY_BIG_TOTALS = _only("total_sales", "greater_than", 1000, "decimal")


def _filled(strategy: str, value: Any = None) -> dict[str, Any]:
    rule = {"column_key": "total_sales", "strategy": strategy}
    return {
        "kind": "fill_missing",
        "rules": [rule if value is None else {**rule, "value": value}],
        "expected_schema": _TOTALS_BY_REGION,
    }


# The planner gives the total a new key. The chart finds it under that one.
_RENAMED = {
    "kind": "rename_columns",
    "renames": [
        {"source_key": "total_sales", "output_key": "sales", "output_label": "Sales"}
    ],
    "expected_schema": [
        _REGION_OF_THE_SHEET,
        {"key": "sales", "label": "Sales", "data_type": "decimal"},
    ],
}
# The total, counted in thousands. That is a new number, and no step added it up.
_IN_THOUSANDS = {
    "kind": "derive_column",
    "expression": {
        "kind": "binary",
        "operator": "safe_divide",
        "left": {"kind": "column_ref", "column_key": "total_sales"},
        "right": {"kind": "literal", "value": 1000, "data_type": "decimal"},
        "zero_division": "null",
    },
    "output_column": _TOTAL,
    "expected_schema": _TOTALS_BY_REGION,
}


def _pivoted(aggregation: str = "sum") -> dict[str, Any]:
    """One row for each month, and the sales of each region in a column of its own."""

    month = {"key": "month", "label": "Month", "data_type": "date"}
    return {
        "kind": "pivot",
        "index_columns": ["month"],
        "pivot_column": "c_0002",
        "value_column": "c_0003",
        "aggregation": aggregation,
        "category_policy": {"mode": "explicit", "values": ["North", "South"]},
        "expected_schema": [
            month,
            {"key": "north", "label": "North", "data_type": "decimal"},
            {"key": "south", "label": "South", "data_type": "decimal"},
        ],
    }


def _per_month_and_region(function: str = "sum") -> tuple[PlanStep, ...]:
    plan = _totals(_SHEET_FOR_THE_AI, "Region", per="month", function=function)
    return PlanProposal.model_validate(plan).steps


_SUMS = _steps(_per_region())
_PIE = _chart("pie", "region", "total_sales")
_FOUR_REGIONS = [("South", 1200), ("North", 2600), ("West", 600), ("East", 1600)]


def _shares(chart: ResultChart | None) -> list[tuple[Any, ...]]:
    """Return each slice with its number and its part of the whole in percent."""

    assert chart is not None, "there is no chart"
    return [(point.x, *point.values, point.share) for point in chart.points]


# -------------------------------------------------------------------- which type


class ChartTypeTests(unittest.TestCase):
    """Which chart a question and a planner mean."""

    def test_the_question_names_the_type(self) -> None:
        """The planner can overlook it, so the words of the question count first."""

        for question, drawn in (
            ("Show sales by region as a pie chart", "pie"),
            ("Show sales by region as a Pie", "pie"),
            ("Show sales by region in a donut chart", "pie"),
            ("Show the share of each region as a doughnut", "pie"),
            ("Draw pie charts of the sales by region", "pie"),
            # It names two types, or none. Then the planner's choice counts.
            ("Is a pie chart or a bar chart better here?", "bar"),
            ("Compare sales by region", "bar"),
        ):
            with self.subTest(question):
                answer = _draw(
                    question,
                    _chart("bar", "region", "total_sales"),
                    _BY_REGION,
                    _FOUR_REGIONS,
                    steps=_SUMS,
                )

                self.assertEqual(answer.chart.type, drawn)

    def test_the_planner_names_the_type_in_its_own_words(self) -> None:
        for kind, drawn in (
            ("pie", "pie"),
            ("Pie chart", "pie"),
            ("donut", "pie"),
            ("doughnut_chart", "pie"),
            ("bar", "bar"),
        ):
            with self.subTest(kind):
                answer = _draw(
                    "Compare sales by region",
                    _chart(kind, "region", "total_sales"),
                    _BY_REGION,
                    _FOUR_REGIONS,
                    steps=_SUMS,
                )

                self.assertEqual(answer.chart.type, drawn)

    def test_an_area_a_scatter_chart_and_a_histogram_have_their_words_too(self) -> None:
        months = [(date(2025, 1, 1), 5), (date(2025, 2, 1), 7)]
        numbers = _columns(price="decimal", units="integer")
        pairs = [(10, 3), (20, 5), (30, 4)]

        for question, kind, columns, rows, drawn in (
            ("Show monthly sales as an area chart", "line", _BY_MONTH, months, "area"),
            ("Show monthly sales as an area", "line", _BY_MONTH, months, "area"),
            ("Show monthly sales", "stacked area", _BY_MONTH, months, "area"),
            ("Show monthly sales", "Area chart", _BY_MONTH, months, "area"),
            (
                "Make a scatter plot of units and price",
                "bar",
                numbers,
                pairs,
                "scatter",
            ),
            (
                "Make a scatter chart of units and price",
                "bar",
                numbers,
                pairs,
                "scatter",
            ),
            (
                "Draw a scatterplot of units and price",
                "line",
                numbers,
                pairs,
                "scatter",
            ),
            (
                "How do units go with the price?",
                "scatter plot",
                numbers,
                pairs,
                "scatter",
            ),
            (
                "How do units go with the price?",
                "scatterplot",
                numbers,
                pairs,
                "scatter",
            ),
        ):
            with self.subTest(question=question, kind=kind):
                choice = _chart(kind, columns[0].key, columns[1].key)

                self.assertEqual(
                    _draw(question, choice, columns, rows).chart.type, drawn
                )
        for question, kind in (
            ("Show a histogram of the price", "bar"),
            ("Show histograms of the price", "bar"),
            ("How is the price spread?", "histogram"),
            ("How is the price spread?", "Histogram chart"),
        ):
            with self.subTest(question=question, kind=kind):
                choice = _chart(kind, "price")

                self.assertEqual(
                    _draw(question, choice, numbers, pairs).chart.type, "histogram"
                )

    def test_a_word_of_the_sheet_is_no_type_of_chart(self) -> None:
        """A sheet can sell pies, and it can have a column that is called Area."""

        for question in (
            "Compare the sales of apple pie by region",
            "Compare the sales of pies and donuts by region in a chart",
            "Show sales by area chart",
            "Show the sales per area chart",
            "Show sales by pie chart",
            "Show the scatter of sales by region",
            "Compare the sales in each area as a chart",
        ):
            with self.subTest(question):
                answer = _draw(
                    question,
                    _chart("bar", "region", "total_sales"),
                    _BY_REGION,
                    _FOUR_REGIONS,
                    steps=_SUMS,
                )

                self.assertEqual(answer.chart.type, "bar")

    def test_a_follow_up_keeps_or_changes_the_type(self) -> None:
        """The newest question of the thread that mentions a chart counts."""

        pie = "Show sales by region as a pie chart"

        for follow_up, drawn in (
            ("now without Central", "pie"),
            ("make it a bar chart", "bar"),
            ("as a donut instead", "pie"),
        ):
            with self.subTest(follow_up):
                answer = _draw(
                    question_about_the_chart(follow_up, (pie,)),
                    _chart("bar", "region", "total_sales"),
                    _BY_REGION,
                    _FOUR_REGIONS,
                    steps=_SUMS,
                )

                self.assertEqual(answer.chart.type, drawn)

    def test_a_type_for_later_names_what_can_be_drawn_now(self) -> None:
        answer = _draw(
            "Show sales by region as a heatmap",
            _PIE,
            _BY_REGION,
            _FOUR_REGIONS,
            steps=_SUMS,
        )

        self.assertEqual(
            answer,
            ChartAnswer(reason=f"Heatmaps aren't available yet. {_AVAILABLE}"),
        )


# ------------------------------------------------------------------------ a pie


class PieTests(unittest.TestCase):
    """A pie says: this is the whole, and these are its parts."""

    def test_totals_are_parts_of_a_whole(self) -> None:
        chart = _draw(
            "Show sales by region as a pie chart",
            _PIE,
            _BY_REGION,
            _FOUR_REGIONS,
            steps=_SUMS,
        ).chart

        # The largest first, whatever the order of the table.
        self.assertEqual(
            _shares(chart),
            [
                ("North", 2600.0, 43.3),
                ("East", 1600.0, 26.7),
                ("South", 1200.0, 20.0),
                ("West", 600.0, 10.0),
            ],
        )
        self.assertEqual(
            (chart.type, chart.title, chart.x_label, chart.x_type, chart.notes),
            ("pie", "Total sales by region", "Region", "string", ()),
        )
        self.assertEqual((chart.total, chart.rest, chart.stacked), (6000.0, 0, False))
        self.assertEqual([series.name for series in chart.series], ["Total sales"])
        self.assertEqual([point.at for point in chart.points], [0, 1, 2, 3])

    def test_counts_are_parts_of_a_whole(self) -> None:
        columns = _columns(region="string", total_sales="integer")

        chart = _draw(
            "Show the number of orders by region as a pie chart",
            _PIE,
            columns,
            [("North", 3), ("South", 1)],
            steps=_steps(_per_region("count")),
        ).chart

        self.assertEqual(_shares(chart), [("North", 3.0, 75.0), ("South", 1.0, 25.0)])
        self.assertEqual(
            (chart.type, chart.value_type, chart.total), ("pie", "integer", 4.0)
        )

    def test_the_shares_always_add_up_to_100(self) -> None:
        """Each rounded on its own, three thirds would be 33.3 + 33.3 + 33.3 = 99.9."""

        for sizes, shares in (
            ((1, 1, 1), [33.4, 33.3, 33.3]),
            ((1, 1, 1, 1, 1, 1), None),
            ((2, 1), [66.7, 33.3]),
            ((999, 1), [99.9, 0.1]),
            ((1_000_000, 1, 1), [100.0, 0.0, 0.0]),
            ((0.1, 0.2, 0.3), [50.0, 33.3, 16.7]),
            ((7, 6, 5, 4, 3, 2, 1), None),
        ):
            with self.subTest(sizes):
                rows = [(f"Region {number}", size) for number, size in enumerate(sizes)]

                chart = _draw(
                    "Show sales by region", _PIE, _BY_REGION, rows, steps=_SUMS
                ).chart

                self.assertEqual(chart.type, "pie")
                self.assertEqual(
                    round(sum(point.share for point in chart.points), 6), 100.0
                )
                for point in chart.points:
                    self.assertEqual(point.share, round(point.share, 1))
                    self.assertLess(
                        abs(point.share - point.values[0] / chart.total * 100), 0.1
                    )
                if shares is not None:
                    self.assertEqual([point.share for point in chart.points], shares)

    def test_more_than_five_names_leave_the_four_highest_and_the_rest(self) -> None:
        """Only five colors are checked, so the smallest are added up as one slice."""

        rows = [(f"Region {size}", size) for size in (30, 70, 10, 50, 20, 60, 40)]

        chart = _draw(
            "Show sales by region as a pie chart", _PIE, _BY_REGION, rows, steps=_SUMS
        ).chart

        self.assertEqual(
            _shares(chart),
            [
                ("Region 70", 70.0, 25.0),
                ("Region 60", 60.0, 21.4),
                ("Region 50", 50.0, 17.9),
                ("Region 40", 40.0, 14.3),
                ("Other", 60.0, 21.4),
            ],
        )
        self.assertEqual((chart.total, chart.rest), (280.0, 3))
        self.assertEqual(
            chart.notes,
            ('The 4 highest of 7. The other 3 are added up as "Other".',),
        )

    def test_five_names_are_five_slices(self) -> None:
        rows = [(f"Region {size}", size) for size in (5, 4, 3, 2, 1)]

        chart = _draw(
            "Show sales by region as a pie chart", _PIE, _BY_REGION, rows, steps=_SUMS
        ).chart

        self.assertEqual(len(chart.points), 5)
        self.assertEqual((chart.rest, chart.notes), (0, ()))

    def test_the_rest_gets_another_name_if_the_sheet_has_its_own_other(self) -> None:
        rows = [
            ("Other", 90),
            ("North", 80),
            ("South", 70),
            ("East", 60),
            ("West", 5),
            ("Centre", 4),
        ]

        chart = _draw(
            "Show sales by region as a pie chart", _PIE, _BY_REGION, rows, steps=_SUMS
        ).chart

        self.assertEqual(
            [point.x for point in chart.points],
            ["Other", "North", "South", "East", "The rest"],
        )
        self.assertEqual(
            chart.notes,
            ('The 4 highest of 6. The other 2 are added up as "The rest".',),
        )

    def test_averages_are_shown_as_bars(self) -> None:
        """The average of two regions isn't the sum of their averages."""

        for function in (
            "mean",
            "median",
            "min",
            "max",
            "count_distinct",
            "standard_deviation",
        ):
            with self.subTest(function):
                chart = _draw(
                    "Show the average sales by region as a pie chart",
                    _PIE,
                    _BY_REGION,
                    _FOUR_REGIONS,
                    steps=_steps(_per_region(function)),
                ).chart

                # Bars keep the order of the table.
                self.assertEqual(
                    _points(chart),
                    [(name, float(size)) for name, size in _FOUR_REGIONS],
                )
                self.assertEqual((chart.type, chart.notes), ("bar", (_NO_TOTALS,)))
                self.assertEqual((chart.total, chart.rest), (None, 0))
                self.assertEqual({point.share for point in chart.points}, {None})

    def test_numbers_that_no_step_added_up_are_shown_as_bars(self) -> None:
        """A price per product is no part of a whole, and a sheet can hold anything."""

        for name, steps in (
            ("no steps", ()),
            ("rows of the sheet", _steps(_ONLY_NORTH_ROWS)),
            ("a new number", _steps(_per_region(), _IN_THOUSANDS)),
            ("filled with the average", _steps(_per_region(), _filled("mean"))),
            ("filled with 5", _steps(_per_region(), _filled("constant", 5))),
        ):
            with self.subTest(name):
                chart = _draw(
                    "Show sales by region as a pie chart",
                    _PIE,
                    _BY_REGION,
                    _FOUR_REGIONS,
                    steps=steps,
                ).chart

                self.assertEqual((chart.type, chart.notes), ("bar", (_NO_TOTALS,)))

    def test_steps_that_keep_every_total_still_make_a_pie(self) -> None:
        renamed = _columns(region="string", sales="decimal")

        for name, steps, columns in (
            ("sorted", _steps(_per_region(), _SORTED), _BY_REGION),
            (
                "only North, then added up",
                _steps(_ONLY_NORTH_ROWS, _per_region()),
                _BY_REGION,
            ),
            (
                "a total that is missing is 0",
                _steps(_per_region(), _filled("constant", 0)),
                _BY_REGION,
            ),
            ("renamed", _steps(_per_region(), _RENAMED), renamed),
        ):
            with self.subTest(name):
                choice = _chart("pie", "region", columns[1].key)

                chart = _draw(
                    "Show sales by region as a pie chart",
                    choice,
                    columns,
                    _FOUR_REGIONS,
                    steps=steps,
                ).chart

                self.assertEqual((chart.type, chart.notes), ("pie", ()))

    def test_a_table_that_leaves_rows_out_is_no_whole(self) -> None:
        """The three highest regions as a full circle would hide the fourth."""

        for name, left_out in (
            ("the top 3", _TOP_THREE),
            ("only the big ones", _ONLY_BIG_TOTALS),
            ("one of each", _ONE_OF_EACH),
        ):
            with self.subTest(name):
                chart = _draw(
                    "Show the top 3 regions by sales as a pie chart",
                    _PIE,
                    _BY_REGION,
                    _FOUR_REGIONS[:3],
                    steps=_steps(_per_region(), left_out, _SORTED),
                ).chart

                self.assertEqual((chart.type, chart.notes), ("bar", (_ROWS_LEFT_OUT,)))

    def test_percentages_that_make_100_are_parts_of_a_whole(self) -> None:
        columns = _columns(region="string", share_of_sales="percentage")
        choice = _chart("pie", "region", "share_of_sales")

        chart = _draw(
            "Show the share of each region as a pie chart",
            choice,
            columns,
            [("North", 62.5), ("South", 25), ("East", 12.5)],
        ).chart

        self.assertEqual(
            _shares(chart),
            [("North", 62.5, 62.5), ("South", 25.0, 25.0), ("East", 12.5, 12.5)],
        )
        self.assertEqual(
            (chart.type, chart.value_type, chart.notes), ("pie", "percentage", ())
        )

        for name, rows, typed in (
            # Margins are percentages too, and they are no parts of anything.
            ("they make 78", [("North", 40), ("South", 38)], "percentage"),
            # 60 and 40 that aren't percentages can be averages.
            ("plain numbers", [("North", 60), ("South", 40)], "decimal"),
        ):
            with self.subTest(name):
                chart = _draw(
                    "Show the margin of each region as a pie chart",
                    choice,
                    _columns(region="string", share_of_sales=typed),
                    rows,
                ).chart

                self.assertEqual((chart.type, chart.notes), ("bar", (_NO_TOTALS,)))

    def test_a_number_below_zero_has_no_slice(self) -> None:
        rows = [("North", 300), ("South", -120.5), ("East", 40)]

        chart = _draw(
            "Show the profit by region as a pie chart",
            _PIE,
            _BY_REGION,
            rows,
            steps=_SUMS,
        ).chart

        self.assertEqual(
            _points(chart), [("North", 300.0), ("South", -120.5), ("East", 40.0)]
        )
        self.assertEqual((chart.type, chart.notes), ("bar", (_BELOW_ZERO,)))

    def test_one_part_is_no_pie(self) -> None:
        for rows in (
            [("North", 300), ("South", 0)],
            [("North", 300), ("South", None), ("East", 0)],
        ):
            with self.subTest(rows):
                chart = _draw(
                    "Show sales by region as a pie chart",
                    _PIE,
                    _BY_REGION,
                    rows,
                    steps=_SUMS,
                ).chart

                self.assertEqual((chart.type, chart.notes), ("bar", (_TOO_FEW_SLICES,)))

    def test_a_name_with_nothing_is_listed_with_0_percent(self) -> None:
        """The page shows it under the pie, so that no name of the table is missing."""

        rows = [("North", 300), ("South", 0), ("East", 100), ("West", None)]

        chart = _draw(
            "Show sales by region as a pie chart", _PIE, _BY_REGION, rows, steps=_SUMS
        ).chart

        self.assertEqual(
            _shares(chart),
            [
                ("North", 300.0, 75.0),
                ("East", 100.0, 25.0),
                ("South", 0.0, 0.0),
                ("West", 0.0, 0.0),
            ],
        )

    def test_a_pie_has_room_for_one_number_per_name(self) -> None:
        two = _columns(region="string", total_sales="decimal", total_costs="decimal")
        split = _columns(region="string", product="string", total_sales="decimal")

        for name, choice, columns, rows in (
            (
                "two numbers",
                _chart("pie", "region", "total_sales", "total_costs"),
                two,
                [("North", 5, 3), ("South", 4, 2)],
            ),
            (
                "split by product",
                _chart("pie", "region", "total_sales", series="product"),
                split,
                [("North", "Laptop", 5), ("South", "Laptop", 4)],
            ),
        ):
            with self.subTest(name):
                chart = _draw(
                    "Show sales by region as a pie chart",
                    choice,
                    columns,
                    rows,
                    steps=_SUMS,
                ).chart

                self.assertEqual(
                    (chart.type, chart.notes), ("bar", (_ONE_NUMBER_PER_SLICE,))
                )

    def test_months_are_names_in_a_pie(self) -> None:
        """A line shows a month without orders as a gap. A pie has no place for one."""

        rows = [(date(2025, 1, 1), 100), (date(2025, 4, 1), 300)]

        chart = _draw(
            "Show sales by month as a pie chart",
            _chart("pie", "month", "total_sales"),
            _BY_MONTH,
            rows,
            steps=_steps_per("month"),
        ).chart

        self.assertEqual(
            _shares(chart),
            [("2025-04-01", 300.0, 75.0), ("2025-01-01", 100.0, 25.0)],
        )
        self.assertEqual((chart.type, chart.x_type), ("pie", "date"))

    def test_a_pie_of_months_that_is_no_pie_becomes_bars_in_the_order_of_time(
        self,
    ) -> None:
        rows = [
            (date(2025, 4, 1), 300),
            (date(2025, 1, 1), -100),
            (date(2025, 2, 1), 50),
        ]

        chart = _draw(
            "Show the profit by month as a pie chart",
            _chart("pie", "month", "total_sales"),
            _BY_MONTH,
            rows,
            steps=_steps_per("month"),
        ).chart

        self.assertEqual(
            _points(chart),
            [
                ("2025-01", -100.0),
                ("2025-02", 50.0),
                ("2025-03", None),
                ("2025-04", 300.0),
            ],
        )
        self.assertEqual((chart.type, chart.notes), ("bar", (_BELOW_ZERO,)))

    def test_what_is_wrong_for_bars_is_wrong_for_a_pie(self) -> None:
        asked = "Show sales by region as a pie chart"

        for name, rows, reason in (
            (
                "the same name twice",
                [("North", 1), ("South", 2), ("North", 3)],
                "No chart, because several rows have the same region.",
            ),
            (
                "two rows without a name",
                [(None, 1), ("South", 2), ("", 3)],
                "No chart, because several rows have no region.",
            ),
            (
                "one row",
                [("North", 1)],
                "No chart, because there is only one value to draw.",
            ),
            (
                "no numbers",
                [("North", None), ("South", None)],
                "No chart, because there are no numbers to draw.",
            ),
        ):
            with self.subTest(name):
                self.assertEqual(
                    _draw(asked, _PIE, _BY_REGION, rows, steps=_SUMS),
                    ChartAnswer(reason=reason),
                )
                # A user who didn't ask for a chart isn't told why there is none.
                self.assertEqual(
                    _draw(
                        "Compare sales by region", _PIE, _BY_REGION, rows, steps=_SUMS
                    ),
                    _NO_REASON,
                )

    def test_one_row_without_a_name_is_a_slice(self) -> None:
        rows = [("North", 3), (None, 1)]

        chart = _draw(
            "Show sales by region as a pie chart", _PIE, _BY_REGION, rows, steps=_SUMS
        ).chart

        self.assertEqual(_shares(chart), [("North", 3.0, 75.0), (None, 1.0, 25.0)])

    def test_mixed_currencies_make_no_pie(self) -> None:
        answer = _draw(
            "Show sales by region as a pie chart",
            _PIE,
            _BY_REGION,
            _FOUR_REGIONS,
            steps=_SUMS,
            mixed_units=True,
        )

        self.assertEqual(
            answer,
            ChartAnswer(
                reason="No chart, because a column has amounts in different currencies."
            ),
        )


# ---------------------------------------------------------------------- an area


_BY_MONTH_AND_REGION = _columns(month="date", region="string", total_sales="decimal")
_AREAS = _chart("area", "month", "total_sales", series="region")
# South sold nothing in February, and nobody sold anything in March.
_SPLIT_ROWS = [
    (date(2025, 1, 1), "North", 100),
    (date(2025, 1, 1), "South", 50),
    (date(2025, 2, 1), "North", 80),
    (date(2025, 4, 1), "North", 70),
    (date(2025, 4, 1), "South", 30),
]


class AreaTests(unittest.TestCase):
    def test_one_area_is_a_line_that_is_filled_down_to_zero(self) -> None:
        chart = _draw(
            "Show monthly sales as an area chart",
            _chart("area", "month", "total_sales"),
            _BY_MONTH,
            [
                (date(2025, 4, 1), 1500),
                (date(2025, 1, 1), 2000),
                (date(2025, 2, 1), 1200),
            ],
            steps=_steps_per("month"),
        ).chart

        self.assertEqual(
            _points(chart),
            # March has no row. For one area that stays a gap, as it is for a line.
            [
                ("2025-01", 2000.0),
                ("2025-02", 1200.0),
                ("2025-03", None),
                ("2025-04", 1500.0),
            ],
        )
        self.assertEqual(
            (chart.type, chart.stacked, chart.x_type, chart.title, chart.notes),
            ("area", False, "period", "Total sales by month", ()),
        )

    def test_totals_of_several_regions_lie_on_top_of_each_other(self) -> None:
        chart = _draw(
            "Show monthly sales by region as an area chart",
            _AREAS,
            _BY_MONTH_AND_REGION,
            _SPLIT_ROWS,
            steps=_per_month_and_region(),
        ).chart

        self.assertEqual([series.name for series in chart.series], ["North", "South"])
        self.assertEqual(
            _points(chart),
            [
                ("2025-01", 100.0, 50.0),
                # The total of no rows is 0, so the top edge is still the total.
                ("2025-02", 80.0, 0.0),
                ("2025-03", 0.0, 0.0),
                ("2025-04", 70.0, 30.0),
            ],
        )
        self.assertEqual(
            (chart.type, chart.stacked, chart.title, chart.notes),
            ("area", True, "Total sales by month and region", (_STACKED,)),
        )

    def test_counts_lie_on_top_of_each_other_as_well(self) -> None:
        chart = _draw(
            "Show the orders per month by region as an area chart",
            _AREAS,
            _BY_MONTH_AND_REGION,
            _SPLIT_ROWS,
            steps=_per_month_and_region("count"),
        ).chart

        self.assertEqual((chart.type, chart.stacked), ("area", True))

    def test_averages_of_several_regions_are_shown_as_lines(self) -> None:
        """Averages on top of each other would add up to a number that means nothing."""

        chart = _draw(
            "Show the average sales per month by region as an area chart",
            _AREAS,
            _BY_MONTH_AND_REGION,
            _SPLIT_ROWS,
            steps=_per_month_and_region("mean"),
        ).chart

        self.assertEqual(
            _points(chart),
            [
                ("2025-01", 100.0, 50.0),
                # An average of no rows is no 0. It stays a gap.
                ("2025-02", 80.0, None),
                ("2025-03", None, None),
                ("2025-04", 70.0, 30.0),
            ],
        )
        self.assertEqual(
            (chart.type, chart.stacked, chart.notes), ("line", False, (_NOT_STACKED,))
        )

    def test_two_different_numbers_are_shown_as_lines(self) -> None:
        """Nobody wants the sum of sales and costs."""

        columns = _columns(month="date", total_sales="decimal", total_costs="decimal")
        sheet = {
            **_SHEET_FOR_THE_AI,
            "columns": [
                *_SHEET_FOR_THE_AI["columns"],
                {"key": "c_0004", "label": "Costs", "data_type": "decimal"},
            ],
        }
        plan = _totals(sheet, per="month", numbers=("Sales", "Costs"))

        chart = _draw(
            "Show monthly sales and costs as an area chart",
            _chart("area", "month", "total_sales", "total_costs"),
            columns,
            [(date(2025, 1, 1), 100, 60), (date(2025, 2, 1), 80, 50)],
            steps=PlanProposal.model_validate(plan).steps,
        ).chart

        self.assertEqual(
            _points(chart), [("2025-01", 100.0, 60.0), ("2025-02", 80.0, 50.0)]
        )
        self.assertEqual(
            (chart.type, chart.stacked, chart.notes), ("line", False, (_NOT_STACKED,))
        )

    def test_the_columns_of_a_pivot_table_are_parts_of_one_total(self) -> None:
        columns = _columns(month="date", north="decimal", south="decimal")
        choice = _chart("area", "month", "north", "south")
        rows = [(date(2025, 1, 1), 100, 50), (date(2025, 2, 1), 80, None)]

        chart = _draw(
            "Show monthly sales by region as an area chart",
            choice,
            columns,
            rows,
            steps=_steps(_pivoted()),
        ).chart

        self.assertEqual(
            _points(chart), [("2025-01-01", 100.0, 50.0), ("2025-02-01", 80.0, 0.0)]
        )
        self.assertEqual(
            (chart.type, chart.stacked, chart.notes), ("area", True, (_STACKED,))
        )

        averages = _draw(
            "Show monthly sales by region as an area chart",
            choice,
            columns,
            rows,
            steps=_steps(_pivoted("mean")),
        ).chart

        self.assertEqual((averages.type, averages.notes), ("line", (_NOT_STACKED,)))

    def test_a_number_below_zero_is_shown_as_lines(self) -> None:
        rows = [*_SPLIT_ROWS, (date(2025, 2, 1), "South", -20)]

        chart = _draw(
            "Show the monthly profit by region as an area chart",
            _AREAS,
            _BY_MONTH_AND_REGION,
            rows,
            steps=_per_month_and_region(),
        ).chart

        self.assertEqual(
            (chart.type, chart.stacked, chart.notes), ("line", False, (_NOT_STACKED,))
        )
        # Nothing was filled in: March still has no numbers.
        self.assertIn(("2025-03", None, None), _points(chart))

    def test_a_gap_is_no_zero_after_rows_were_left_out(self) -> None:
        """After "only totals above 1,000", a missing total wasn't 0."""

        steps = PlanProposal.model_validate(
            _plan_with_steps(
                *(_totals(_SHEET_FOR_THE_AI, "Region", per="month")["steps"]),
                _ONLY_BIG_TOTALS,
                sheet=_SHEET_FOR_THE_AI,
            )
        ).steps

        chart = _draw(
            "Show monthly sales by region as an area chart",
            _AREAS,
            _BY_MONTH_AND_REGION,
            _SPLIT_ROWS,
            steps=steps,
        ).chart

        self.assertEqual(
            (chart.type, chart.stacked, chart.notes), ("line", False, (_NOT_STACKED,))
        )
        self.assertIn(("2025-02", 80.0, None), _points(chart))

        # With a number at every place, nothing has to be guessed.
        full = [*_SPLIT_ROWS[:3], (date(2025, 2, 1), "South", 70)]
        chart = _draw(
            "Show monthly sales by region as an area chart",
            _AREAS,
            _BY_MONTH_AND_REGION,
            full,
            steps=steps,
        ).chart

        self.assertEqual((chart.type, chart.stacked), ("area", True))

    def test_an_area_over_names_is_shown_as_bars(self) -> None:
        chart = _draw(
            "Show sales by region as an area chart",
            _chart("area", "region", "total_sales"),
            _BY_REGION,
            _FOUR_REGIONS,
            steps=_SUMS,
        ).chart

        self.assertEqual(
            _points(chart), [(name, float(size)) for name, size in _FOUR_REGIONS]
        )
        self.assertEqual(
            (chart.type, chart.stacked, chart.notes),
            ("bar", False, (_AREA_NEEDS_TIME,)),
        )

    def test_an_area_over_numbers_keeps_their_distance(self) -> None:
        columns = _columns(week="integer", total_sales="decimal")

        chart = _draw(
            "Show the sales per week as an area chart",
            _chart("area", "week", "total_sales"),
            columns,
            [(10, 5), (1, 7), (2, 9)],
        ).chart

        self.assertEqual(_points(chart), [(1, 7.0), (2, 9.0), (10, 5.0)])
        self.assertEqual([point.at for point in chart.points], [1, 2, 10])
        self.assertEqual(chart.type, "area")

    def test_a_long_time_shows_its_last_500_days(self) -> None:
        columns = _columns(day="date", total_sales="decimal")
        first = date(2023, 1, 1).toordinal()
        rows = [
            (date.fromordinal(first + number), number) for number in range(0, 1300, 2)
        ]

        chart = _draw(
            "Show daily sales as an area chart",
            _chart("area", "day", "total_sales"),
            columns,
            rows,
        ).chart

        self.assertEqual((chart.type, len(chart.points)), ("area", MAX_LINE_POINTS))
        self.assertEqual(chart.notes, ("The last 500 of 650 points.",))
        self.assertEqual(chart.points[-1].values, (1298.0,))


# ------------------------------------------------------------------ a scatter chart


_PRODUCTS = _columns(product="string", price=("currency", "USD"), units="integer")
_DOTS = _chart("scatter", "price", "units")
_THREE_PRODUCTS = [("Laptop", 1200, 3), ("Phone", 800, 8), ("Tablet", 300, 12)]
_ASK_FOR_DOTS = "Make a scatter plot of units against price"


def _dots(chart: ResultChart | None) -> list[tuple[Any, ...]]:
    """Return each dot: where it is along the bottom, its numbers and its name."""

    assert chart is not None, "there is no chart"
    return [(point.x, *point.values, point.name) for point in chart.points]


class ScatterTests(unittest.TestCase):
    def test_each_row_is_a_dot(self) -> None:
        chart = _draw(_ASK_FOR_DOTS, _DOTS, _PRODUCTS, _THREE_PRODUCTS).chart

        # From left to right, so that the arrow keys go through them in order.
        self.assertEqual(
            _dots(chart),
            [(300.0, 12.0, "Tablet"), (800.0, 8.0, "Phone"), (1200.0, 3.0, "Laptop")],
        )
        self.assertEqual([point.at for point in chart.points], [300, 800, 1200])
        self.assertEqual(
            (chart.type, chart.title, chart.notes),
            ("scatter", "Units against price (USD)", ()),
        )
        self.assertEqual(
            (chart.x_label, chart.x_type, chart.x_unit),
            ("Price", "currency", "USD"),
        )
        self.assertEqual(
            (chart.value_label, chart.value_type, chart.value_unit),
            ("Units", "integer", None),
        )
        self.assertEqual((chart.name_label, chart.name_type), ("Product", "string"))
        self.assertEqual([series.name for series in chart.series], ["Units"])

    def test_rows_with_the_same_numbers_are_all_drawn(self) -> None:
        """Bars need one row per name. Dots don't: two orders can be alike."""

        rows = [("Laptop", 1200, 3), ("Laptop", 1200, 3), ("Phone", 800, 3)]

        chart = _draw(_ASK_FOR_DOTS, _DOTS, _PRODUCTS, rows).chart

        self.assertEqual(
            _dots(chart),
            [(800.0, 3.0, "Phone"), (1200.0, 3.0, "Laptop"), (1200.0, 3.0, "Laptop")],
        )

    def test_a_column_splits_the_dots_into_up_to_three_colors(self) -> None:
        columns = _columns(region="string", price="decimal", units="integer")
        choice = _chart("scatter", "price", "units", series="region")
        rows = [("South", 30, 4), ("North", 10, 9), ("South", 20, 6), (None, 40, 1)]

        chart = _draw(_ASK_FOR_DOTS, choice, columns, rows).chart

        # The colors keep the order of the table. A dot has a number in its own color.
        self.assertEqual(
            [series.name for series in chart.series], ["South", "North", None]
        )
        self.assertEqual(
            _points(chart),
            [
                (10.0, None, 9.0, None),
                (20.0, 6.0, None, None),
                (30.0, 4.0, None, None),
                (40.0, None, None, 1.0),
            ],
        )
        self.assertEqual(
            (chart.title, chart.notes), ("Units against price, by region", ())
        )
        # The region is the color already, so it isn't the name of a dot as well.
        self.assertEqual(
            (chart.name_label, {point.name for point in chart.points}), (None, {None})
        )

    def test_more_than_three_colors_are_one_color(self) -> None:
        """Any two colors can be neighbours here, and only three passed that check."""

        columns = _columns(region="string", price="decimal", units="integer")
        choice = _chart("scatter", "price", "units", series="region")
        rows = [(f"Region {number}", number, number * 2) for number in range(1, 5)]

        chart = _draw(_ASK_FOR_DOTS, choice, columns, rows).chart

        self.assertEqual([series.name for series in chart.series], ["Units"])
        self.assertEqual(
            _points(chart), [(1.0, 2.0), (2.0, 4.0), (3.0, 6.0), (4.0, 8.0)]
        )
        self.assertEqual(
            (chart.title, chart.notes),
            (
                "Units against price",
                ("Not colored by region, because it has more than three values.",),
            ),
        )

    def test_a_row_without_one_of_its_numbers_is_left_out(self) -> None:
        for rows, note in (
            (
                [*_THREE_PRODUCTS, ("Watch", None, 5)],
                "1 row has no price or no units, so it isn't in the chart.",
            ),
            (
                [
                    *_THREE_PRODUCTS,
                    ("Watch", None, 5),
                    ("Cable", 9, None),
                    ("Case", None, None),
                ],
                "3 rows have no price or no units, so they aren't in the chart.",
            ),
        ):
            with self.subTest(note):
                chart = _draw(_ASK_FOR_DOTS, _DOTS, _PRODUCTS, rows).chart

                self.assertEqual(len(chart.points), 3)
                self.assertEqual(chart.notes, (note,))

    def test_one_dot_is_no_chart(self) -> None:
        rows = [("Laptop", 1200, 3), ("Phone", None, 8), ("Tablet", 300, None)]
        reason = "No chart, because fewer than two rows have both numbers."

        self.assertEqual(
            _draw(_ASK_FOR_DOTS, _DOTS, _PRODUCTS, rows), ChartAnswer(reason=reason)
        )
        self.assertEqual(
            _draw("How do units go with the price?", _DOTS, _PRODUCTS, rows), _NO_REASON
        )

    def test_many_rows_are_shown_as_500_dots(self) -> None:
        """Picked evenly, and with the dots that lie farthest out."""

        columns = _columns(price="decimal", units="decimal")
        # A cloud that is dense on the left, with one dot far above and one far below.
        rows = [(math.sqrt(number), (number * 37) % 101) for number in range(12_000)]
        rows[5_000] = (rows[5_000][0], 9_999)
        rows[7_000] = (rows[7_000][0], -9_999)

        chart = _draw(_ASK_FOR_DOTS, _DOTS, columns, rows).chart

        dots = _points(chart)
        self.assertEqual(len(dots), MAX_LINE_POINTS)
        self.assertEqual(
            chart.notes,
            (
                "500 of 12,000 rows, picked evenly. "
                "The lowest and the highest are among them.",
            ),
        )
        self.assertEqual((dots[0][0], dots[-1][0]), (0.0, math.sqrt(11_999)))
        self.assertEqual(
            (min(up for _, up in dots), max(up for _, up in dots)),
            (-9_999.0, 9_999.0),
        )
        # Every dot is a row of the table.
        self.assertLessEqual(
            {(across, up) for across, up in dots},
            {(float(a), float(b)) for a, b in rows},
        )
        # Where the rows are dense, the dots are too: half of them lie left of the
        # middle row.
        middle = math.sqrt(6_000)
        left = sum(across < middle for across, _ in dots)
        self.assertAlmostEqual(left / len(dots), 0.5, delta=0.01)

    def test_exactly_500_rows_are_all_drawn(self) -> None:
        columns = _columns(price="decimal", units="decimal")
        rows = [(number, number % 7) for number in range(MAX_LINE_POINTS)]

        chart = _draw(_ASK_FOR_DOTS, _DOTS, columns, rows).chart

        self.assertEqual((len(chart.points), chart.notes), (MAX_LINE_POINTS, ()))

    def test_a_scatter_chart_needs_two_number_columns(self) -> None:
        """Names along the bottom are groups, and groups are compared with bars."""

        sums = _draw(
            "Make a scatter plot of the sales by region",
            _chart("scatter", "region", "total_sales"),
            _BY_REGION,
            _FOUR_REGIONS,
            steps=_SUMS,
        ).chart

        self.assertEqual(
            _points(sums), [(name, float(size)) for name, size in _FOUR_REGIONS]
        )
        self.assertEqual((sums.type, sums.notes), ("bar", (_TWO_NUMBER_COLUMNS,)))

        three = _columns(
            region="string", price="decimal", units="integer", costs="decimal"
        )
        for name, choice in (
            ("two numbers up the side", _chart("scatter", "price", "units", "costs")),
            ("no number up the side", _chart("scatter", "price")),
        ):
            with self.subTest(name):
                answer = _draw(
                    _ASK_FOR_DOTS,
                    choice,
                    three,
                    [("North", 1, 2, 3), ("South", 4, 5, 6)],
                )

                # Bars with numbers as their names would be no better.
                self.assertEqual(answer, ChartAnswer(reason=_COULD_NOT_DRAW))

    def test_the_same_column_twice_is_no_chart(self) -> None:
        answer = _draw(
            _ASK_FOR_DOTS,
            _chart("scatter", "price", "price"),
            _PRODUCTS,
            _THREE_PRODUCTS,
        )

        self.assertEqual(answer, ChartAnswer(reason=_COULD_NOT_DRAW))

    def test_the_name_of_a_dot_is_a_column_that_names_a_row(self) -> None:
        rows = [
            (date(2025, 1, 6), "A long note about it", "Laptop", 1200, 3),
            (date(2025, 1, 7), "", "Phone", 800, 8),
        ]

        for name, columns, label in (
            # A product says more than the day of its sale, and a comment is no name.
            (
                "a product",
                _columns(
                    date="date",
                    comment="string",
                    product="string",
                    price="decimal",
                    units="integer",
                ),
                "Product",
            ),
            (
                "only a date",
                _columns(
                    date="date",
                    comment="string",
                    weight="decimal",
                    price="decimal",
                    units="integer",
                ),
                "Date",
            ),
        ):
            with self.subTest(name):
                chart = _draw(_ASK_FOR_DOTS, _DOTS, columns, rows).chart

                self.assertEqual(chart.name_label, label)
        numbers_only = _columns(price="decimal", units="integer")

        chart = _draw(_ASK_FOR_DOTS, _DOTS, numbers_only, [(1, 2), (3, 4)]).chart

        self.assertEqual((chart.name_label, chart.name_type), (None, None))
        self.assertEqual(_dots(chart), [(1.0, 2.0, None), (3.0, 4.0, None)])

    def test_a_date_names_a_dot_as_the_table_shows_it(self) -> None:
        columns = _columns(date="date", price="decimal", units="integer")

        chart = _draw(
            _ASK_FOR_DOTS,
            _DOTS,
            columns,
            [(date(2025, 1, 6), 1, 2), (date(2025, 1, 7), 3, 4)],
        ).chart

        self.assertEqual((chart.name_label, chart.name_type), ("Date", "date"))
        self.assertEqual(
            [point.name for point in chart.points], ["2025-01-06", "2025-01-07"]
        )

    def test_mixed_currencies_make_no_scatter_chart(self) -> None:
        answer = _draw(
            _ASK_FOR_DOTS, _DOTS, _PRODUCTS, _THREE_PRODUCTS, mixed_units=True
        )

        self.assertEqual(
            answer,
            ChartAnswer(
                reason="No chart, because a column has amounts in different currencies."
            ),
        )


# -------------------------------------------------------------------- a histogram


_ORDERS = _columns(order="string", sales=("currency", "USD"))
_COUNT_SALES = _chart("histogram", "sales")
_ASK_FOR_GROUPS = "Show a histogram of the sales"


def _groups(chart: ResultChart | None) -> list[tuple[Any, int]]:
    """Return where each group starts and how many rows it holds."""

    assert chart is not None, "there is no chart"
    return [(point.x, int(point.values[0])) for point in chart.points]


def _orders(*sales: Any) -> list[tuple[str, Any]]:
    return [(f"Order {number}", amount) for number, amount in enumerate(sales, start=1)]


class HistogramTests(unittest.TestCase):
    def test_the_rows_are_counted_in_groups_with_round_edges(self) -> None:
        chart = _draw(
            _ASK_FOR_GROUPS,
            _COUNT_SALES,
            _ORDERS,
            _orders(12.5, 18, 22, 22, 35, 41, 47.5, 60),
        ).chart

        # From 10 to under 20, from 20 to under 30 and so on. The last group also holds
        # its upper edge, so that 60 doesn't get a group of its own.
        self.assertEqual(_groups(chart), [(10, 2), (20, 2), (30, 1), (40, 2), (50, 1)])
        self.assertEqual([point.at for point in chart.points], [10, 20, 30, 40, 50])
        self.assertEqual(
            (chart.type, chart.title, chart.group_width, chart.notes),
            ("histogram", "Number of rows by sales (USD)", 10.0, ()),
        )
        self.assertEqual(
            (chart.x_label, chart.x_type, chart.x_unit), ("Sales", "currency", "USD")
        )
        self.assertEqual(
            (chart.value_label, chart.value_type, chart.value_unit),
            ("Rows", "integer", None),
        )
        self.assertEqual([series.name for series in chart.series], ["Rows"])

    def test_every_row_is_counted_once(self) -> None:
        for count in (2, 3, 9, 40, 1_000, 30_000):
            with self.subTest(count):
                numbers = [((number * 7919) % 1_000) / 7 for number in range(count)]

                chart = _draw(
                    _ASK_FOR_GROUPS, _COUNT_SALES, _ORDERS, _orders(*numbers)
                ).chart

                groups = _groups(chart)
                width = chart.group_width
                self.assertEqual(sum(size for _, size in groups), count)
                # Between 2 and about 20 groups, all as wide as the first.
                self.assertTrue(2 <= len(groups) <= 22, len(groups))
                for (start, _), (following, _) in zip(groups, groups[1:]):
                    self.assertAlmostEqual(following - start, width, places=6)
                # Counted again here, apart from the backend.
                expected = Counter(
                    min(len(groups) - 1, int((number - groups[0][0]) // width))
                    for number in numbers
                )
                self.assertEqual(
                    [size for _, size in groups],
                    [expected[group] for group in range(len(groups))],
                )
                self.assertLessEqual(groups[0][0], min(numbers))
                self.assertGreaterEqual(groups[-1][0] + width, max(numbers))

    def test_whole_numbers_that_are_few_get_a_group_each(self) -> None:
        columns = _columns(order="string", rating="integer")

        chart = _draw(
            "Show a histogram of the ratings",
            _chart("histogram", "rating"),
            columns,
            _orders(1, 2, 2, 4, 5, 5, 5),
        ).chart

        # Nobody gave a 3. That is a group with no rows, and it is still there.
        self.assertEqual(_groups(chart), [(1, 1), (2, 2), (3, 0), (4, 1), (5, 3)])
        self.assertEqual(
            (chart.group_width, chart.x_type, chart.title),
            (1.0, "integer", "Number of rows by rating"),
        )

    def test_whole_numbers_that_are_many_get_groups_of_whole_numbers(self) -> None:
        columns = _columns(person="string", age="integer")

        chart = _draw(
            "Show a histogram of the age",
            _chart("histogram", "age"),
            columns,
            _orders(18, 25, 31, 47, 52, 52, 64, 80),
        ).chart

        # From 0 to 19, from 20 to 39 and so on. The 80 starts a group: with whole
        # numbers, a group can be named by its first and its last one.
        self.assertEqual(_groups(chart), [(0, 1), (20, 2), (40, 3), (60, 1), (80, 1)])
        self.assertEqual(chart.group_width, 20.0)

        for ages in (
            range(0, 250, 7),
            range(1_000, 9_000, 13),
            (1, 2, 400),
            (-50, 0, 50),
        ):
            with self.subTest(ages=ages):
                chart = _draw(
                    "Show a histogram of the age",
                    _chart("histogram", "age"),
                    columns,
                    _orders(*ages),
                ).chart

                self.assertEqual(chart.group_width % 1, 0)
                self.assertEqual({start % 1 for start, _ in _groups(chart)}, {0})
                self.assertEqual(sum(size for _, size in _groups(chart)), len(ages))

    def test_a_number_on_an_edge_belongs_to_the_group_that_starts_there(self) -> None:
        """0.3 / 0.1 is 2.9999999999999996 for a computer."""

        chart = _draw(
            _ASK_FOR_GROUPS, _COUNT_SALES, _ORDERS, _orders(0.0, 0.1, 0.3, 0.3, 0.45)
        ).chart

        self.assertEqual(
            _groups(chart), [(0.0, 1), (0.1, 1), (0.2, 0), (0.3, 2), (0.4, 1)]
        )
        self.assertEqual(chart.group_width, 0.1)

    def test_numbers_below_zero_start_on_a_round_edge_too(self) -> None:
        chart = _draw(
            _ASK_FOR_GROUPS, _COUNT_SALES, _ORDERS, _orders(-35, -10, 0, 5, 20)
        ).chart

        self.assertEqual(_groups(chart), [(-40, 1), (-20, 1), (0, 3)])
        self.assertEqual(chart.group_width, 20.0)

    def test_small_and_large_numbers_get_edges_of_their_size(self) -> None:
        for numbers, width in (
            ((0.001, 0.002, 0.0045, 0.006), 0.001),
            ((1_200_000, 3_400_000, 5_100_000, 9_900_000), 2_000_000),
            ((99.5, 100, 100.5, 101.25), 0.5),
        ):
            with self.subTest(numbers):
                chart = _draw(
                    _ASK_FOR_GROUPS, _COUNT_SALES, _ORDERS, _orders(*numbers)
                ).chart

                self.assertAlmostEqual(chart.group_width, width)
                self.assertEqual(sum(size for _, size in _groups(chart)), len(numbers))
                for start, _ in _groups(chart):
                    # No 0.30000000000000004 as the name of a group.
                    self.assertLessEqual(len(repr(float(start))), 12, start)

    def test_rows_without_a_number_are_not_counted(self) -> None:
        for sales, note in (
            ((5, None, 20, 30), "1 row has no sales, so it isn't in the chart."),
            (
                (5, None, 20, None, 30),
                "2 rows have no sales, so they aren't in the chart.",
            ),
        ):
            with self.subTest(note):
                chart = _draw(
                    _ASK_FOR_GROUPS, _COUNT_SALES, _ORDERS, _orders(*sales)
                ).chart

                self.assertEqual(sum(size for _, size in _groups(chart)), 3)
                self.assertEqual(chart.notes, (note,))

    def test_one_value_is_no_histogram(self) -> None:
        for sales, reason in (
            ((5,), "No chart, because there is only one value to draw."),
            ((5, None, None), "No chart, because there is only one value to draw."),
            ((), "No chart, because there is only one value to draw."),
            ((5, 5, 5.0), "No chart, because every row has the same sales."),
        ):
            with self.subTest(sales):
                rows = _orders(*sales)

                self.assertEqual(
                    _draw(_ASK_FOR_GROUPS, _COUNT_SALES, _ORDERS, rows),
                    ChartAnswer(reason=reason),
                )
                self.assertEqual(
                    _draw("How are the sales spread?", _COUNT_SALES, _ORDERS, rows),
                    _NO_REASON,
                )

    def test_the_planner_can_name_the_column_in_three_ways(self) -> None:
        rows = _orders(10, 20, 35)

        for choice in (
            _chart("histogram", "sales"),
            {"type": "histogram", "x": None, "y": ["sales"]},
            _chart("histogram", "sales", "sales"),
            {"type": "histogram", "x": "Sales", "y": "sales", "series": None},
        ):
            with self.subTest(choice):
                chart = _draw(_ASK_FOR_GROUPS, choice, _ORDERS, rows).chart

                self.assertEqual((chart.type, chart.x_label), ("histogram", "Sales"))

    def test_a_table_of_groups_is_shown_as_bars(self) -> None:
        """Its rows are groups already. Counting them again would be a wrong chart."""

        chart = _draw(
            "Show a histogram of the sales by region",
            _chart("histogram", "region", "total_sales"),
            _BY_REGION,
            _FOUR_REGIONS,
            steps=_SUMS,
        ).chart

        self.assertEqual(
            _points(chart), [(name, float(size)) for name, size in _FOUR_REGIONS]
        )
        self.assertEqual((chart.type, chart.notes), ("bar", (_NOTHING_TO_COUNT,)))

        # The planner sent bars, and the question asked for a histogram.
        chart = _draw(
            "Show a histogram of the sales by region",
            _chart("bar", "region", "total_sales"),
            _BY_REGION,
            _FOUR_REGIONS,
        ).chart

        self.assertEqual((chart.type, chart.notes), ("bar", (_NOTHING_TO_COUNT,)))

    def test_names_can_not_be_counted_in_groups_of_numbers(self) -> None:
        for choice in (
            _chart("histogram", "order"),
            _chart("histogram", "a column that isn't there"),
            _chart("histogram", ""),
        ):
            with self.subTest(choice):
                answer = _draw(_ASK_FOR_GROUPS, choice, _ORDERS, _orders(1, 2, 3))

                self.assertEqual(answer, ChartAnswer(reason=_COULD_NOT_DRAW))

    def test_mixed_currencies_make_no_histogram(self) -> None:
        answer = _draw(
            _ASK_FOR_GROUPS, _COUNT_SALES, _ORDERS, _orders(1, 2, 3), mixed_units=True
        )

        self.assertEqual(
            answer,
            ChartAnswer(
                reason="No chart, because a column has amounts in different currencies."
            ),
        )

    def test_100_000_rows_are_counted_quickly(self) -> None:
        numbers = [((number * 7919) % 100_003) / 13 for number in range(100_000)]
        rows = [(None, number) for number in numbers]
        started = time.perf_counter()

        chart = _draw(_ASK_FOR_GROUPS, _COUNT_SALES, _ORDERS, rows).chart

        self.assertLess(time.perf_counter() - started, 2.0)
        self.assertEqual(sum(size for _, size in _groups(chart)), 100_000)
        self.assertLessEqual(len(chart.points), 22)


# ------------------------------------------------------------------- what is sent


class ChartReplyTests(unittest.TestCase):
    """Each chart is sent with what its type has, and without the rest."""

    def test_bars_and_lines_are_sent_as_they_were_before(self) -> None:
        chart = _draw(
            "Compare sales by region",
            _chart("bar", "region", "total_sales"),
            _BY_REGION,
            _FOUR_REGIONS,
        ).chart

        self.assertEqual(
            sorted(chart.model_dump(mode="json")),
            [
                "notes",
                "points",
                "series",
                "title",
                "type",
                "value_type",
                "value_unit",
                "x_label",
                "x_type",
            ],
        )
        self.assertEqual(
            chart.model_dump(mode="json")["points"][0],
            {"x": "South", "at": 0.0, "values": [1200.0]},
        )

    def test_a_pie_is_sent_with_its_shares_and_its_total(self) -> None:
        sent = _draw(
            "Show sales by region as a pie chart",
            _PIE,
            _BY_REGION,
            _FOUR_REGIONS,
            steps=_SUMS,
        ).chart.model_dump(mode="json")

        self.assertEqual(sent["total"], 6000.0)
        self.assertEqual(
            sent["points"][0],
            {"x": "North", "at": 0.0, "values": [2600.0], "share": 43.3},
        )
        # Nothing was added up as "Other", so that isn't sent.
        self.assertNotIn("rest", sent)
        self.assertNotIn("stacked", sent)

    def test_a_slice_of_nothing_still_has_its_share(self) -> None:
        rows = [("North", 3), ("South", 1), ("East", 0)]

        sent = _draw(
            "Show sales by region as a pie chart", _PIE, _BY_REGION, rows, steps=_SUMS
        ).chart.model_dump(mode="json")

        self.assertEqual(
            sent["points"][-1], {"x": "East", "at": 2.0, "values": [0.0], "share": 0.0}
        )

    def test_a_scatter_chart_is_sent_with_the_names_of_its_dots(self) -> None:
        sent = _draw(_ASK_FOR_DOTS, _DOTS, _PRODUCTS, _THREE_PRODUCTS).chart.model_dump(
            mode="json"
        )

        self.assertEqual(
            sent["points"][0],
            {"x": 300.0, "at": 300.0, "values": [12.0], "name": "Tablet"},
        )
        self.assertEqual(
            (
                sent["x_unit"],
                sent["value_label"],
                sent["name_label"],
                sent["name_type"],
            ),
            ("USD", "Units", "Product", "string"),
        )
        self.assertNotIn("total", sent)

    def test_a_histogram_is_sent_with_the_width_of_its_groups(self) -> None:
        sent = _draw(
            _ASK_FOR_GROUPS, _COUNT_SALES, _ORDERS, _orders(10, 20, 35)
        ).chart.model_dump(mode="json")

        self.assertEqual(sent["group_width"], 5.0)
        self.assertEqual(sent["points"][0], {"x": 10.0, "at": 10.0, "values": [1.0]})
        self.assertNotIn("name_label", sent)

    def test_stacked_areas_say_so(self) -> None:
        sent = _draw(
            "Show monthly sales by region as an area chart",
            _AREAS,
            _BY_MONTH_AND_REGION,
            _SPLIT_ROWS,
            steps=_per_month_and_region(),
        ).chart.model_dump(mode="json")

        self.assertIs(sent["stacked"], True)

    def test_what_is_left_out_can_be_read_back(self) -> None:
        """The page's types say that these fields can be missing."""

        for chart in (
            _draw(
                "Compare sales by region",
                _chart("bar", "region", "total_sales"),
                _BY_REGION,
                _FOUR_REGIONS,
            ).chart,
            _draw(
                "Show sales by region as a pie chart",
                _PIE,
                _BY_REGION,
                _FOUR_REGIONS,
                steps=_SUMS,
            ).chart,
            _draw(_ASK_FOR_DOTS, _DOTS, _PRODUCTS, _THREE_PRODUCTS).chart,
        ):
            with self.subTest(chart.type):
                self.assertEqual(
                    ResultChart.model_validate(chart.model_dump(mode="json")), chart
                )
                self.assertEqual(
                    ResultChart.model_validate_json(chart.model_dump_json()), chart
                )

    def test_the_schema_of_the_api_still_names_every_field(self) -> None:
        """A serializer with a return type would turn these into "any object"."""

        point = ChartPoint.model_json_schema(mode="serialization")
        chart = ResultChart.model_json_schema(mode="serialization")

        self.assertEqual(
            sorted(point["properties"]), ["at", "name", "share", "values", "x"]
        )
        self.assertLessEqual(
            {
                "group_width",
                "name_label",
                "name_type",
                "rest",
                "stacked",
                "total",
                "value_label",
                "x_unit",
            },
            set(chart["properties"]),
        )
        self.assertEqual(
            chart["properties"]["type"]["enum"],
            ["bar", "line", "area", "pie", "scatter", "histogram"],
        )


# ------------------------------------------------------------------ the whole path


# 60 orders of a shop. The numbers are made up, and they repeat in no simple way.
_SHOP = (
    ("Order", "Product", "Price", "Units"),
    *(
        (
            f"A-{number:03d}",
            ("Laptop", "Phone", "Tablet")[number % 3],
            200 + (number * 37) % 900,
            1 + (number * 7) % 12,
        )
        for number in range(60)
    ),
)
# The same shop with a comment on each order, and one order without a price.
_SHOP_WITH_A_GAP = (
    _SHOP[0],
    *_SHOP[1:6],
    ("A-900", "Phone", None, 4),
)


def _averages(
    sheet: dict[str, Any], *groups: str, per: str | None = None
) -> dict[str, Any]:
    """Like `_totals`, but with the average, and under its own name."""

    plan = _totals(sheet, *groups, per=per, function="mean")
    # An average of whole numbers has decimals.
    average = {"key": "average_sales", "label": "Average sales", "data_type": "decimal"}
    for step in plan["steps"]:
        for column in step["expected_schema"]:
            if column["key"] == "total_sales":
                column.update(average)
        for metric in step.get("metrics", ()):
            metric["output_column"].update(average)
    return plan


def _chosen(sheet: dict[str, Any], *labels: str) -> dict[str, Any]:
    """Return the rows themselves, with these columns."""

    by_label = {item["label"]: item for item in sheet["columns"]}
    columns = [by_label[label] for label in labels]
    return _plan_with_steps(
        {
            "kind": "select_columns",
            "column_keys": [column["key"] for column in columns],
            "expected_schema": columns,
        },
        sheet=sheet,
    )


def _as_a_pie(group: str, *, top: int | None = None, average: bool = False):
    def reply(context: dict[str, Any]) -> dict[str, Any]:
        sheet = context["input_datasets"][0]
        plan = _averages(sheet, group) if average else _totals(sheet, group)
        number = "average_sales" if average else "total_sales"
        if top:
            plan = _plan_with_steps(
                *plan["steps"],
                {
                    "kind": "top_rows",
                    "order_by": [{"column_key": number, "direction": "descending"}],
                    "limit": top,
                    "expected_schema": plan["steps"][-1]["expected_schema"],
                },
                sheet=sheet,
            )
        return {**plan, "chart": _chart("pie", _key_of(plan, group), number)}

    return reply


def _as_areas(*, split: bool, average: bool = False):
    def reply(context: dict[str, Any]) -> dict[str, Any]:
        sheet = context["input_datasets"][0]
        groups = ("Region",) if split else ()
        make = _averages if average else _totals
        plan = make(sheet, *groups, per="month")
        return {
            **plan,
            "chart": _chart(
                "area",
                "month",
                "average_sales" if average else "total_sales",
                series=_key_of(plan, "Region") if split else None,
            ),
        }

    return reply


def _as_dots(*labels: str, split: str | None = None):
    def reply(context: dict[str, Any]) -> dict[str, Any]:
        plan = _chosen(context["input_datasets"][0], *labels)
        return {
            **plan,
            "chart": _chart(
                "scatter",
                _key_of(plan, "Price"),
                _key_of(plan, "Units"),
                series=_key_of(plan, split) if split else None,
            ),
        }

    return reply


def _counted(label: str):
    def reply(context: dict[str, Any]) -> dict[str, Any]:
        plan = _chosen(context["input_datasets"][0], label)
        return {
            **plan,
            "chart": {"type": "histogram", "x": _key_of(plan, label), "y": []},
        }

    return reply


def _groups_counted_as_a_histogram(context: dict[str, Any]) -> dict[str, Any]:
    """A planner that adds up first: there is nothing left to count."""

    plan = _totals(context["input_datasets"][0], "Region")
    return {
        **plan,
        "chart": _chart("histogram", _key_of(plan, "Region"), "total_sales"),
    }


_PIE_OF_REGIONS = "Show the sales of each region as a pie chart"
_PIE_OF_PRODUCTS = "Show sales by product as a pie chart"
_PIE_OF_AVERAGES = "Show the average sales by region as a pie chart"
_PIE_OF_THE_TOP = "Show the top 3 regions by sales as a pie chart"
_AREA = "Show monthly sales as an area chart"
_AREAS_BY_REGION = "Show monthly sales by region as an area chart"
_AREAS_OF_AVERAGES = "Show the average sales per month by region as an area chart"
_SCATTER = "Make a scatter plot of units against price"
_SCATTER_BY_PRODUCT = "Make a scatter plot of units against price, colored by product"
_HISTOGRAM = "Show a histogram of the price"
_HISTOGRAM_OF_UNITS = "Show a histogram of the units"
_HISTOGRAM_OF_GROUPS = "Show a histogram of the sales by region"
# What the scripted planner replies to each question.
_REPLIES: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    _PIE_OF_REGIONS: _as_a_pie("Region"),
    _PIE_OF_PRODUCTS: _as_a_pie("Product"),
    _PIE_OF_AVERAGES: _as_a_pie("Region", average=True),
    _PIE_OF_THE_TOP: _as_a_pie("Region", top=3),
    _AREA: _as_areas(split=False),
    _AREAS_BY_REGION: _as_areas(split=True),
    _AREAS_OF_AVERAGES: _as_areas(split=True, average=True),
    _SCATTER: _as_dots("Order", "Product", "Price", "Units"),
    _SCATTER_BY_PRODUCT: _as_dots(
        "Order", "Product", "Price", "Units", split="Product"
    ),
    _HISTOGRAM: _counted("Price"),
    _HISTOGRAM_OF_UNITS: _counted("Units"),
    _HISTOGRAM_OF_GROUPS: _groups_counted_as_a_histogram,
}


def _scripted_planner(question: dict[str, Any]) -> dict[str, Any]:
    if "planning_context" not in question:
        return _well_behaved_model(question)
    return _REPLIES[question["planning_context"]["prompt"]](
        question["planning_context"]
    )


def _about_sales(text: str) -> Question:
    return Question(text, _SALES, date_columns=("Date",))


_QUESTIONS = {
    "a pie": _about_sales(_PIE_OF_REGIONS),
    "a pie of 45 products": Question(_PIE_OF_PRODUCTS, _MANY_PRODUCTS),
    "a pie of averages": _about_sales(_PIE_OF_AVERAGES),
    "a pie of the top 3": _about_sales(_PIE_OF_THE_TOP),
    "an area": _about_sales(_AREA),
    "areas by region": _about_sales(_AREAS_BY_REGION),
    "areas of averages": _about_sales(_AREAS_OF_AVERAGES),
    "a scatter chart": Question(_SCATTER, _SHOP),
    "a scatter chart in colors": Question(_SCATTER_BY_PRODUCT, _SHOP),
    "a scatter chart with a gap": Question(_SCATTER, _SHOP_WITH_A_GAP),
    "a histogram": Question(_HISTOGRAM, _SHOP),
    "a histogram of whole numbers": Question(_HISTOGRAM_OF_UNITS, _SHOP),
    "a histogram of groups": _about_sales(_HISTOGRAM_OF_GROUPS),
}


def _month_of(day: int) -> str:
    """Return the month of a date of the sheet, as a chart names it: "2025-01"."""

    return f"{date.fromordinal(date(1899, 12, 30).toordinal() + day):%Y-%m}"


class WholeMoreChartsPathTests(unittest.TestCase):
    """The page's request, the real backend and MongoDB, and the chart of the answer.

    Every number of a chart is compared with one that is calculated here, apart from
    the backend.
    """

    answers: dict[str, dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.answers = ask_the_backend(_QUESTIONS, _scripted_planner)

    def _chart(self, name: str) -> dict[str, Any]:
        """Return the chart of an answer whose table is there as well."""

        rows_of(self.answers[name])
        chart = self.answers[name]["chart"]["chart"]
        self.assertIsNotNone(chart, self.answers[name]["chart"])
        self.assertIsNone(self.answers[name]["chart"]["reason"])
        return chart

    def test_every_answer_has_its_table_and_its_sentence(self) -> None:
        """A chart is only added. Whatever its type, the answer is the table."""

        for name, answer in self.answers.items():
            with self.subTest(name):
                self.assertEqual(answer["run"]["status"], "succeeded")
                self.assertTrue(rows_of(answer))
                self.assertEqual(
                    answer["plan"]["approval_policy"]["plan_approval_required"],
                    False,
                )
        self.assertEqual(
            sentence_of(self.answers["a pie"]["result"]["preview"]),
            "North has the highest total sales: 2,600.",
        )

    def test_a_pie_of_the_sales_by_region(self) -> None:
        chart = self._chart("a pie")
        by_region = _sum_by(_SALES, "Region")
        whole = sum(by_region.values())

        self.assertEqual(
            (chart["type"], chart["title"], chart["notes"], chart["total"]),
            ("pie", "Total sales by region", [], whole),
        )
        self.assertEqual(
            [(point["x"], point["values"]) for point in chart["points"]],
            [
                (region, [float(total)])
                for region, total in sorted(
                    by_region.items(), key=lambda item: -item[1]
                )
            ],
        )
        for point in chart["points"]:
            self.assertAlmostEqual(
                point["share"], by_region[point["x"]] / whole * 100, delta=0.1
            )
        self.assertEqual(
            round(sum(point["share"] for point in chart["points"]), 6), 100.0
        )
        self.assertNotIn("rest", chart)

    def test_a_pie_of_45_products_adds_up_the_smallest_41(self) -> None:
        chart = self._chart("a pie of 45 products")
        sales = sorted(
            _sum_by(_MANY_PRODUCTS, "Product").items(), key=lambda item: -item[1]
        )
        whole = sum(total for _, total in sales)

        self.assertEqual(chart["type"], "pie")
        self.assertEqual(
            [point["values"][0] for point in chart["points"]],
            [
                *(float(total) for _, total in sales[:4]),
                float(sum(total for _, total in sales[4:])),
            ],
        )
        self.assertEqual(chart["points"][-1]["x"], "Other")
        # Products with the same sales can come in any order, so only their sales count.
        self.assertEqual((chart["rest"], chart["total"]), (41, whole))
        self.assertEqual(
            chart["notes"],
            ['The 4 highest of 45. The other 41 are added up as "Other".'],
        )
        self.assertEqual(
            round(sum(point["share"] for point in chart["points"]), 6), 100.0
        )
        # The table still has every product.
        self.assertEqual(
            self.answers["a pie of 45 products"]["execution"]["metrics"]["output_rows"],
            45,
        )

    def test_a_pie_of_averages_is_shown_as_bars(self) -> None:
        chart = self._chart("a pie of averages")
        names, *rows = _SALES
        sales: dict[str, list[float]] = defaultdict(list)
        for row in rows:
            sales[row[names.index("Region")]].append(row[names.index("Sales")])

        self.assertEqual((chart["type"], chart["notes"]), ("bar", [_NO_TOTALS]))
        self.assertEqual(chart["title"], "Average sales by region")
        self.assertEqual(
            {point["x"]: round(point["values"][0], 6) for point in chart["points"]},
            {
                region: round(sum(amounts) / len(amounts), 6)
                for region, amounts in sales.items()
            },
        )
        self.assertNotIn("total", chart)
        self.assertNotIn("share", chart["points"][0])

    def test_a_pie_of_the_top_3_is_shown_as_bars(self) -> None:
        chart = self._chart("a pie of the top 3")
        top = sorted(_sum_by(_SALES, "Region").items(), key=lambda item: -item[1])[:3]

        self.assertEqual((chart["type"], chart["notes"]), ("bar", [_ROWS_LEFT_OUT]))
        self.assertEqual(
            [(point["x"], point["values"]) for point in chart["points"]],
            [(region, [float(total)]) for region, total in top],
        )

    def test_one_area_keeps_the_gap_of_a_month_without_orders(self) -> None:
        chart = self._chart("an area")
        by_month = _sum_by(_SALES, "Date", month=True)

        self.assertEqual(
            (chart["type"], chart["title"], chart["x_type"], chart["notes"]),
            ("area", "Total sales by month", "period", []),
        )
        self.assertEqual(
            {point["x"]: point["values"] for point in chart["points"]},
            {
                "2025-01": [by_month["2025-01"]],
                "2025-02": [by_month["2025-02"]],
                "2025-03": [None],
                "2025-04": [by_month["2025-04"]],
                "2025-05": [by_month["2025-05"]],
            },
        )
        self.assertNotIn("stacked", chart)

    def test_areas_by_region_lie_on_top_of_each_other(self) -> None:
        chart = self._chart("areas by region")
        names, *rows = _SALES
        expected: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for row in rows:
            sale = dict(zip(names, row))
            expected[_month_of(sale["Date"])][sale["Region"]] += sale["Sales"]
        regions = [series["name"] for series in chart["series"]]

        self.assertEqual(sorted(regions), ["East", "North", "South", "West"])
        self.assertEqual(
            (chart["type"], chart["stacked"], chart["notes"]),
            ("area", True, [_STACKED]),
        )
        self.assertEqual(chart["title"], "Total sales by month and region")
        self.assertEqual(
            {
                point["x"]: dict(zip(regions, point["values"]))
                for point in chart["points"]
            },
            {
                # A region without a sale in a month has 0 there, and so has every
                # region in March.
                month: {region: float(expected[month][region]) for region in regions}
                for month in ("2025-01", "2025-02", "2025-03", "2025-04", "2025-05")
            },
        )
        # The top edge of each month is the total of that month.
        by_month = _sum_by(_SALES, "Date", month=True)
        for point in chart["points"]:
            self.assertEqual(sum(point["values"]), by_month.get(point["x"], 0))

    def test_areas_of_averages_are_shown_as_lines(self) -> None:
        chart = self._chart("areas of averages")

        self.assertEqual((chart["type"], chart["notes"]), ("line", [_NOT_STACKED]))
        self.assertNotIn("stacked", chart)
        march = next(point for point in chart["points"] if point["x"] == "2025-03")
        self.assertEqual(set(march["values"]), {None})

    def test_a_scatter_chart_has_a_dot_for_each_order(self) -> None:
        chart = self._chart("a scatter chart")
        _, *orders = _SHOP

        self.assertEqual(
            (chart["type"], chart["title"], chart["notes"]),
            ("scatter", "Units against price", []),
        )
        self.assertEqual(
            (
                chart["x_label"],
                chart["value_label"],
                chart["name_label"],
                chart["name_type"],
            ),
            ("Price", "Units", "Order", "string"),
        )
        self.assertEqual(
            sorted(
                (point["name"], point["x"], *point["values"])
                for point in chart["points"]
            ),
            sorted(
                (order, float(price), float(units)) for order, _, price, units in orders
            ),
        )
        places = [point["at"] for point in chart["points"]]
        self.assertEqual(places, sorted(places))
        self.assertEqual(len(rows_of(self.answers["a scatter chart"])), 20)
        self.assertEqual(
            self.answers["a scatter chart"]["execution"]["metrics"]["output_rows"], 60
        )

    def test_a_scatter_chart_in_three_colors(self) -> None:
        chart = self._chart("a scatter chart in colors")
        _, *orders = _SHOP
        products = [series["name"] for series in chart["series"]]

        self.assertEqual(products, ["Laptop", "Phone", "Tablet"])
        self.assertEqual(chart["title"], "Units against price, by product")
        dots = []
        for point in chart["points"]:
            ((product, units),) = [
                (product, units)
                for product, units in zip(products, point["values"])
                if units is not None
            ]
            dots.append((point["name"], product, point["x"], units))
        self.assertEqual(
            sorted(dots),
            sorted(
                (order, product, float(price), float(units))
                for order, product, price, units in orders
            ),
        )

    def test_an_order_without_a_price_is_no_dot(self) -> None:
        chart = self._chart("a scatter chart with a gap")

        self.assertEqual(len(chart["points"]), 5)
        self.assertEqual(
            chart["notes"],
            ["1 row has no price or no units, so it isn't in the chart."],
        )
        self.assertNotIn("A-900", {point["name"] for point in chart["points"]})

    def test_a_histogram_counts_every_order_once(self) -> None:
        chart = self._chart("a histogram")
        prices = [price for _, _, price, _ in _SHOP[1:]]
        width = chart["group_width"]
        starts = [point["x"] for point in chart["points"]]

        self.assertEqual(
            (chart["type"], chart["title"], chart["value_label"], chart["notes"]),
            ("histogram", "Number of rows by price", "Rows", []),
        )
        self.assertEqual(chart["x_label"], "Price")
        # 60 prices from 200 to 1,088 make five groups with round edges.
        self.assertEqual((width, starts), (200.0, [200.0, 400.0, 600.0, 800.0, 1000.0]))
        self.assertEqual(
            [point["values"] for point in chart["points"]],
            [
                [float(sum(start <= price < start + width for price in prices))]
                for start in starts
            ],
        )
        self.assertEqual(sum(point["values"][0] for point in chart["points"]), 60)
        # The table is the rows themselves.
        self.assertEqual(
            self.answers["a histogram"]["execution"]["metrics"]["output_rows"], 60
        )

    def test_a_histogram_of_whole_numbers_has_a_group_for_each(self) -> None:
        chart = self._chart("a histogram of whole numbers")
        units = Counter(units for _, _, _, units in _SHOP[1:])

        self.assertEqual(
            (chart["type"], chart["group_width"], chart["x_type"]),
            ("histogram", 1.0, "integer"),
        )
        self.assertEqual(
            {point["x"]: point["values"][0] for point in chart["points"]},
            {float(number): float(units[number]) for number in range(1, 13)},
        )

    def test_a_histogram_of_groups_is_shown_as_bars(self) -> None:
        chart = self._chart("a histogram of groups")

        self.assertEqual((chart["type"], chart["notes"]), ("bar", [_NOTHING_TO_COUNT]))
        self.assertEqual(
            {point["x"]: point["values"] for point in chart["points"]},
            {
                region: [float(total)]
                for region, total in _sum_by(_SALES, "Region").items()
            },
        )
