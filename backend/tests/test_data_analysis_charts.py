"""P22: a chart under the result table.

The planner only chooses: "a line, the month along the bottom, the total sales". Normal
code checks that choice and takes every number from the finished result. Whatever is
wrong with a chart, the table and its sentence stay.
"""

from __future__ import annotations

import unittest
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apis.analysis_executions import router
from apis.deps import current_user_id, verify_internal_secret
from scripts.data_analysis_agent.runtime.execution.results.charts import (
    ChartAnswer,
    ResultChart,
    design_chart,
    draw_chart,
)
from scripts.data_analysis_agent.runtime.execution.results.reader import (
    ResultUnavailableError,
)
from scripts.data_analysis_agent.runtime.models.executions import ExecutionMetrics
from scripts.data_analysis_agent.runtime.models.plans import (
    PLANNER_PROMPT_VERSION,
    AnalysisPlan,
    PlanChart,
    PlanColumn,
    PlanProposal,
    PlanStep,
)
from scripts.data_analysis_agent.runtime.models.runs import (
    AnalysisRunStatus,
    RunIssueSummary,
)
from scripts.data_analysis_agent.runtime.planning.planner import (
    PLANNER_SYSTEM_PROMPT,
    _normalize_proposal_payload,
    _planner_output_contract,
)
from scripts.data_analysis_agent.runtime.repositories.executions import (
    InMemoryExecutionRepository,
)
from scripts.data_analysis_agent.runtime.repositories.plans import (
    AnalysisPlanNotFoundError,
)
from scripts.data_analysis_agent.runtime.services.execution_reader import (
    ExecutionReadService,
)
from tests.test_data_analysis_answer_path import (
    _plan_for,
    _plan_with_steps,
    _well_behaved_model,
)
from tests.test_data_analysis_phase9_execution import _plan as _any_plan
from tests.test_data_analysis_phase9_execution_api import (
    _FakeRunService,
    _artifacts,
    _execution,
    _run,
)
from tests.whole_backend import (
    Question,
    ask_the_backend,
    notes_of,
    rows_of,
    sentence_of,
)


# ------------------------------------------------------------- what the AI replies


def _totals(
    sheet: dict[str, Any],
    *groups: str,
    numbers: Sequence[str] = ("Sales",),
    per: str | None = None,
    typed: str = "date",
    order: str | None = None,
    cast_to: str | None = None,
    function: str = "sum",
) -> dict[str, Any]:
    """Add up the numbers per group, as real Gemini writes it.

    `per="month"` makes a column with the month of the date first. `order` sorts the
    totals: "ascending" or "descending". `cast_to="period"` writes the month the way
    real Gemini did when it was asked for P22: a cast around date_trunc, so the month
    is a label such as "2025-01", and the months sorted. `function="mean"` makes
    averages instead of totals, under the same names.
    """

    by_label = {item["label"]: item for item in sheet["columns"]}
    steps: list[dict[str, Any]] = []
    keys = [by_label[name] for name in groups]
    when = None
    if per:
        when = {"key": per, "label": per.capitalize(), "data_type": cast_to or typed}
        day = {
            "kind": "cast",
            "expression": {
                "kind": "column_ref",
                "column_key": by_label["Date"]["key"],
            },
            "target_type": "date",
        }
        period: dict[str, Any] = {
            "kind": "date_trunc",
            "granularity": per,
            "expression": day,
        }
        if cast_to:
            period = {
                "kind": "cast",
                "expression": period,
                "target_type": cast_to,
                "failure_policy": "null",
            }
        steps.append(
            {
                "kind": "derive_column",
                "expression": period,
                "output_column": when,
                "expected_schema": [*sheet["columns"], when],
            }
        )
        keys = [when, *keys]
    totals = [
        {
            **by_label[name],
            "key": f"total_{name.lower()}",
            "label": f"Total {name.lower()}",
        }
        for name in numbers
    ]
    steps.append(
        {
            "kind": "aggregate",
            "group_by": [column["key"] for column in keys],
            "metrics": [
                {
                    "input_column_key": by_label[name]["key"],
                    "function": function,
                    "output_column": total,
                }
                for name, total in zip(numbers, totals)
            ],
            "expected_schema": [*keys, *totals],
        }
    )
    if order:
        steps.append(
            {
                "kind": "sort_rows",
                "keys": [{"column_key": totals[0]["key"], "direction": order}],
                "expected_schema": [*keys, *totals],
            }
        )
    if when and cast_to:
        steps.append(
            {
                "kind": "sort_rows",
                "keys": [{"column_key": when["key"], "direction": "ascending"}],
                "expected_schema": [*keys, *totals],
            }
        )
    return _plan_with_steps(*steps, sheet=sheet)


def _rows_from_north(sheet: dict[str, Any]) -> dict[str, Any]:
    region = {item["label"]: item for item in sheet["columns"]}["Region"]
    return _plan_with_steps(
        {
            "kind": "filter_rows",
            "predicate": {
                "kind": "compare",
                "operator": "equal",
                "left": {"kind": "column_ref", "column_key": region["key"]},
                "right": {"kind": "literal", "value": "North", "data_type": "string"},
            },
            "expected_schema": sheet["columns"],
        },
        sheet=sheet,
    )


def _chart(kind: str, x: str, *y: str, series: str | None = None) -> dict[str, Any]:
    return {"type": kind, "x": x, "y": list(y), "series": series}


def _key_of(plan: dict[str, Any], label: str) -> str:
    """Return the key of a column of the result, as the planner has to write it."""

    columns = plan["steps"][-1]["expected_schema"]
    return {column["label"]: column["key"] for column in columns}[label]


# A sheet as the planner sees it, for the tests that only need the steps of a plan.
_SHEET_FOR_THE_AI = {
    "alias": "sheet",
    "row_count": 8,
    "columns": [
        {"key": "c_0001", "label": "Date", "data_type": "date"},
        {"key": "c_0002", "label": "Region", "data_type": "string"},
        {"key": "c_0003", "label": "Sales", "data_type": "decimal"},
    ],
}


def _steps_per(
    period: str,
    typed: str = "date",
    cast_to: str | None = None,
) -> tuple[PlanStep, ...]:
    plan = _totals(_SHEET_FOR_THE_AI, per=period, typed=typed, cast_to=cast_to)
    return PlanProposal.model_validate(plan).steps


# ----------------------------------------------------------------------- the rules


def _columns(**columns: str | tuple[str, str]) -> list[PlanColumn]:
    """Make columns by key. The label is the key in words: "Total sales"."""

    made = []
    for key, kind in columns.items():
        data_type, unit = (kind, None) if isinstance(kind, str) else kind
        label = key.replace("_", " ").capitalize()
        made.append(PlanColumn(key=key, label=label, data_type=data_type, unit=unit))
    return made


def _draw(
    question: str,
    choice: object,
    columns: Sequence[PlanColumn],
    rows: Iterable[Sequence[Any]],
    *,
    steps: Sequence[PlanStep] = (),
    mixed_units: bool = False,
) -> ChartAnswer:
    design = design_chart(
        choice=PlanChart.from_reply(choice),
        question=question,
        columns=columns,
        steps=steps,
        mixed_units=mixed_units,
    )
    if isinstance(design, ChartAnswer):
        return design
    return draw_chart(design, rows, columns)


def _points(chart: ResultChart | None) -> list[tuple[Any, ...]]:
    """Return each place along the bottom with its numbers, such as ("North", 100)."""

    assert chart is not None, "there is no chart"
    return [(point.x, *point.values) for point in chart.points]


# What a user reads when a type of chart isn't built yet.
_AVAILABLE = "Bar, line, area, pie and scatter charts are, and histograms too."
_BY_REGION = _columns(region="string", total_sales="decimal")
_BARS = _chart("bar", "region", "total_sales")
_BY_MONTH = _columns(month="date", total_sales="decimal")
_LINE = _chart("line", "month", "total_sales")
_NO_REASON = ChartAnswer()


class ChartRuleTests(unittest.TestCase):
    """What normal code makes of the planner's choice."""

    def test_bars_compare_groups(self) -> None:
        answer = _draw(
            "Compare sales by region",
            _BARS,
            _BY_REGION,
            [("North", 2600), ("South", 1200.5), ("East", 1600)],
        )

        chart = answer.chart
        self.assertEqual(
            _points(chart),
            [("North", 2600.0), ("South", 1200.5), ("East", 1600.0)],
        )
        self.assertEqual(
            (chart.type, chart.title, chart.x_label, chart.x_type, chart.notes),
            ("bar", "Total sales by region", "Region", "string", ()),
        )
        self.assertEqual([series.name for series in chart.series], ["Total sales"])

    def test_a_line_shows_a_month_without_orders_as_a_gap(self) -> None:
        """The table has no row for March, so a line would go from February to April."""

        chart = _draw(
            "Show monthly sales as a line chart",
            _LINE,
            _BY_MONTH,
            [
                (date(2025, 4, 1), 1500),
                (date(2025, 1, 1), 2000),
                (date(2025, 2, 1), 1200),
                (date(2025, 5, 1), 1800),
            ],
            steps=_steps_per("month"),
        ).chart

        self.assertEqual(
            _points(chart),
            [
                ("2025-01", 2000.0),
                ("2025-02", 1200.0),
                ("2025-03", None),
                ("2025-04", 1500.0),
                ("2025-05", 1800.0),
            ],
        )
        self.assertEqual([point.at for point in chart.points], [0, 1, 2, 3, 4])
        # The page writes a month label as "Jun 2025", and a date as "Jun 1, 2025".
        self.assertEqual((chart.type, chart.x_type), ("line", "period"))
        self.assertEqual(chart.title, "Total sales by month")
        self.assertEqual(chart.notes, ())

    def test_month_labels_of_the_sheet_show_their_gap_too(self) -> None:
        for labels, expected in (
            (("2025-01", "2025-02", "2025-04"), "2025-03"),
            (("2024 Q4", "2025 Q2", "2025 Q1", "2025 Q4"), "2025 Q3"),
            (("2021", "2023", "2024"), "2022"),
            (("FY2021", "FY2023"), "FY2022"),
        ):
            with self.subTest(labels):
                chart = _draw(
                    "Show sales over time",
                    _chart("line", "period", "total_sales"),
                    _columns(period="period", total_sales="decimal"),
                    [(label, 10) for label in labels],
                ).chart

                gaps = [point.x for point in chart.points if point.values == (None,)]
                self.assertEqual(gaps, [expected])
                self.assertEqual(
                    [point.x for point in chart.points],
                    sorted(point.x for point in chart.points),
                )

    def test_weeks_and_quarters_of_a_plan_show_their_gaps(self) -> None:
        monday = date(2025, 6, 2)
        for period, typed, values, expected in (
            (
                "week",
                "date",
                [monday, monday + timedelta(days=14)],
                ["2025-06-02", "2025-06-09", "2025-06-16"],
            ),
            (
                "quarter",
                "date",
                [date(2025, 1, 1), date(2025, 7, 1)],
                ["2025 Q1", "2025 Q2", "2025 Q3"],
            ),
            # A period column of a plan holds labels, not days.
            ("month", "period", ["2025-01", "2025-03"], ["2025-01", "2025-02", "2025-03"]),
            ("year", "date", [date(2023, 1, 1), date(2025, 1, 1)], ["2023", "2024", "2025"]),
            (
                "day",
                "date",
                [date(2025, 2, 27), date(2025, 3, 1)],
                ["2025-02-27", "2025-02-28", "2025-03-01"],
            ),
        ):
            with self.subTest(period):
                chart = _draw(
                    "Show sales over time",
                    _chart("line", period, "total_sales"),
                    _columns(**{period: typed, "total_sales": "decimal"}),
                    [(value, 10) for value in values],
                    steps=_steps_per(period, typed),
                ).chart

                self.assertEqual([point.x for point in chart.points], expected)
                self.assertEqual(chart.points[1].values, (None,))

    def test_a_month_inside_a_cast_is_still_a_month_of_the_plan(self) -> None:
        """Real Gemini wrote cast(date_trunc(...)). The gap must not get lost in it."""

        for typed, values, expected in (
            ("period", ["2025-01", "2025-03"], ["2025-01", "2025-02", "2025-03"]),
            (
                "date",
                [date(2025, 1, 1), date(2025, 3, 1)],
                ["2025-01", "2025-02", "2025-03"],
            ),
        ):
            with self.subTest(typed):
                chart = _draw(
                    "Show sales over time",
                    _chart("line", "month", "total_sales"),
                    _columns(month=typed, total_sales="decimal"),
                    [(value, 10) for value in values],
                    steps=_steps_per("month", cast_to=typed),
                ).chart

                self.assertEqual([point.x for point in chart.points], expected)
                self.assertEqual(chart.points[1].values, (None,))
                self.assertEqual((chart.type, chart.x_type), ("line", "period"))

    def test_dates_of_the_sheet_keep_their_real_distance(self) -> None:
        """Nobody knows if these are months or days, so no gap is made up."""

        chart = _draw(
            "Show sales over time",
            _chart("line", "date", "total_sales"),
            _columns(date="date", total_sales="decimal"),
            [
                (date(2025, 4, 1), 1500),
                (date(2025, 1, 1), 2000),
                (date(2025, 2, 1), 1200),
            ],
        ).chart

        self.assertEqual(
            _points(chart),
            [("2025-01-01", 2000.0), ("2025-02-01", 1200.0), ("2025-04-01", 1500.0)],
        )
        self.assertEqual([point.at for point in chart.points], [0, 31, 90])
        self.assertEqual(chart.x_type, "date")

    def test_a_line_over_names_becomes_bars(self) -> None:
        """Names come in alphabetical order, with Friday before Monday."""

        answer = _draw(
            "Show sales by weekday as a line chart",
            _chart("line", "weekday", "total_sales"),
            _columns(weekday="string", total_sales="decimal"),
            [("Friday", 5), ("Monday", 9), ("Thursday", 4)],
        )

        self.assertEqual(answer.chart.type, "bar")
        self.assertEqual(
            answer.chart.notes,
            ("Shown as bars: a line needs dates or numbers along the bottom.",),
        )
        self.assertEqual(
            _points(answer.chart),
            [("Friday", 5.0), ("Monday", 9.0), ("Thursday", 4.0)],
        )

    def test_period_labels_without_an_order_become_bars(self) -> None:
        chart = _draw(
            "Show sales per season as a line chart",
            _chart("line", "season", "total_sales"),
            _columns(season="period", total_sales="decimal"),
            [("Spring 2025", 5), ("Autumn 2025", 9)],
        ).chart

        self.assertEqual(chart.type, "bar")
        self.assertEqual(
            chart.notes,
            ("Shown as bars: a line needs dates or numbers along the bottom.",),
        )

    def test_a_line_can_run_over_numbers(self) -> None:
        chart = _draw(
            "Show sales per weekday as a line",
            _chart("line", "weekday", "total_sales"),
            _columns(weekday="integer", total_sales="decimal"),
            [(5, 50), (1, 10), (3, 30)],
        ).chart

        self.assertEqual(_points(chart), [(1, 10.0), (3, 30.0), (5, 50.0)])
        self.assertEqual([point.at for point in chart.points], [1, 3, 5])
        self.assertEqual((chart.type, chart.notes), ("line", ()))

    def test_an_empty_value_is_a_gap_and_never_a_zero(self) -> None:
        for kind, columns, rows in (
            ("bar", _BY_REGION, [("North", 100), ("South", None), ("East", 0)]),
            (
                "line",
                _BY_MONTH,
                [
                    (date(2025, 1, 1), 100),
                    (date(2025, 2, 1), None),
                    (date(2025, 3, 1), 0),
                ],
            ),
        ):
            with self.subTest(kind):
                chart = _draw(
                    "Show sales",
                    _chart(kind, columns[0].key, "total_sales"),
                    columns,
                    rows,
                    steps=_steps_per("month"),
                ).chart

                self.assertEqual(
                    [point.values for point in chart.points],
                    [(100.0,), (None,), (0.0,)],
                )

    def test_negative_numbers_are_drawn_as_they_are(self) -> None:
        chart = _draw(
            "Compare profit by region",
            _chart("bar", "region", "total_profit"),
            _columns(region="string", total_profit="decimal"),
            [("North", 300), ("South", -120.5), ("East", -40)],
        ).chart

        self.assertEqual(
            _points(chart),
            [("North", 300.0), ("South", -120.5), ("East", -40.0)],
        )

    def test_two_numbers_per_group_get_two_colors(self) -> None:
        chart = _draw(
            "Compare sales and costs by region",
            _chart("bar", "region", "total_sales", "total_costs"),
            _columns(region="string", total_sales="decimal", total_costs="decimal"),
            [("North", 2600, 1450), ("South", 1200, None)],
        ).chart

        self.assertEqual(
            [series.name for series in chart.series],
            ["Total sales", "Total costs"],
        )
        self.assertEqual(
            _points(chart),
            [("North", 2600.0, 1450.0), ("South", 1200.0, None)],
        )
        self.assertEqual(chart.title, "Total sales and total costs by region")

    def test_a_second_column_splits_the_bars(self) -> None:
        chart = _draw(
            "Compare sales by region and product",
            _chart("bar", "region", "total_sales", series="product"),
            _columns(region="string", product="string", total_sales="decimal"),
            [
                ("North", "Laptop", 1200),
                ("North", "Phone", 900),
                ("South", "Phone", 800),
                ("South", "Tablet", 400),
            ],
        ).chart

        self.assertEqual(
            [(series.name, series.data_type) for series in chart.series],
            [("Laptop", "string"), ("Phone", "string"), ("Tablet", "string")],
        )
        # North sold no tablets. That is a gap, and no bar of 0.
        self.assertEqual(
            _points(chart),
            [("North", 1200.0, 900.0, None), ("South", None, 800.0, 400.0)],
        )
        self.assertEqual(chart.title, "Total sales by region and product")

    def test_a_split_line_keeps_the_months_in_order(self) -> None:
        chart = _draw(
            "Show monthly sales by region as a line chart",
            _chart("line", "month", "total_sales", series="region"),
            _columns(month="date", region="string", total_sales="decimal"),
            [
                (date(2025, 2, 1), "South", 5),
                (date(2025, 1, 1), "North", 1),
                (date(2025, 2, 1), "North", 2),
            ],
            steps=_steps_per("month"),
        ).chart

        self.assertEqual([series.name for series in chart.series], ["South", "North"])
        self.assertEqual(
            _points(chart),
            [("2025-01", None, 1.0), ("2025-02", 5.0, 2.0)],
        )

    def test_two_units_never_share_a_chart(self) -> None:
        columns = _columns(region="string", total_sales="decimal", margin="percentage")
        choice = _chart("bar", "region", "total_sales", "margin")
        rows = [("North", 2600, 12), ("South", 1200, 8)]

        self.assertEqual(_draw("Compare the regions", choice, columns, rows), _NO_REASON)
        self.assertEqual(
            _draw("Compare the regions in a chart", choice, columns, rows),
            ChartAnswer(
                reason="No chart, because total sales and margin have different "
                "units."
            ),
        )
        # Two currencies are two units as well.
        self.assertEqual(
            _draw(
                "Compare the regions in a chart",
                _chart("bar", "region", "sales_eur", "sales_usd"),
                _columns(
                    region="string",
                    sales_eur=("currency", "EUR"),
                    sales_usd=("currency", "USD"),
                ),
                [("North", 1, 2), ("South", 3, 4)],
            ).chart,
            None,
        )

    def test_mixed_currencies_in_one_column_get_no_chart(self) -> None:
        """ "€200" and "$100" count as 200 and 100, so one bar would be twice the other."""

        rows = [("North", 200), ("South", 100)]

        self.assertEqual(
            _draw("Show sales by region", _BARS, _BY_REGION, rows, mixed_units=True),
            _NO_REASON,
        )
        self.assertEqual(
            _draw(
                "Show sales by region as a bar chart",
                _BARS,
                _BY_REGION,
                rows,
                mixed_units=True,
            ),
            ChartAnswer(
                reason="No chart, because a column has amounts in different "
                "currencies."
            ),
        )

    def test_more_than_five_colors_get_no_chart(self) -> None:
        reason = "No chart, because it would need more than five colors."
        six = {f"number_{number}": "decimal" for number in range(6)}
        products = [("North", f"Product {number}", number) for number in range(6)]

        for name, answer in {
            "six numbers": _draw(
                "Chart the regions",
                _chart("bar", "region", *six),
                _columns(region="string", **six),
                [("North", *range(6)), ("South", *range(6))],
            ),
            "six products": _draw(
                "Chart the regions",
                _chart("bar", "region", "total_sales", series="product"),
                _columns(region="string", product="string", total_sales="decimal"),
                [*products, ("South", "Product 0", 1)],
            ),
            "two numbers and a split": _draw(
                "Chart the regions",
                _chart("bar", "region", "a", "b", series="product"),
                _columns(region="string", product="string", a="decimal", b="decimal"),
                [("North", "Laptop", 1, 2), ("South", "Laptop", 3, 4)],
            ),
        }.items():
            with self.subTest(name):
                self.assertEqual(answer, ChartAnswer(reason=reason))

    def test_a_single_point_is_no_chart(self) -> None:
        self.assertEqual(
            _draw("Chart the total sales", _BARS, _BY_REGION, [("North", 2600)]),
            ChartAnswer(reason="No chart, because there is only one value to draw."),
        )
        self.assertEqual(
            _draw("What are the total sales?", _BARS, _BY_REGION, [("North", 2600)]),
            _NO_REASON,
        )
        self.assertEqual(
            _draw("Chart the total sales", _BARS, _BY_REGION, []),
            ChartAnswer(reason="No chart, because there is only one value to draw."),
        )
        self.assertEqual(
            _draw(
                "Chart the total sales",
                _BARS,
                _BY_REGION,
                [("North", None), ("South", None)],
            ),
            ChartAnswer(reason="No chart, because there are no numbers to draw."),
        )

    def test_two_rows_with_the_same_label_are_no_chart(self) -> None:
        """Two bars would have the same name. A list of orders looks like this."""

        self.assertEqual(
            _draw(
                "Chart the orders from North",
                _BARS,
                _BY_REGION,
                [("North", 1200), ("North", 900), ("South", 5)],
            ),
            ChartAnswer(reason="No chart, because several rows have the same region."),
        )

    def test_too_many_bars_show_the_highest_and_say_so(self) -> None:
        columns = _columns(product="string", total_sales="decimal", total_costs="decimal")
        # 45 products, and the table isn't sorted by their sales.
        rows = [(f"Product {number}", (number * 7) % 45, number) for number in range(45)]

        chart = _draw(
            "Compare sales by product",
            _chart("bar", "product", "total_sales"),
            columns,
            rows,
        ).chart

        self.assertEqual(chart.notes, ("The 20 highest of 45.",))
        self.assertEqual(
            [point.values[0] for point in chart.points],
            [float(number) for number in range(44, 24, -1)],
        )

        # Two bars per product: fewer products fit, and the note says what they are
        # sorted by.
        two = _draw(
            "Compare sales and costs by product",
            _chart("bar", "product", "total_sales", "total_costs"),
            columns,
            rows,
        ).chart
        self.assertEqual(two.notes, ("The 20 highest of 45, by total sales.",))
        self.assertEqual(len(two.points), 20)

    def test_a_table_of_the_lowest_shows_the_lowest(self) -> None:
        chart = _draw(
            "Which products sell the least?",
            _chart("bar", "product", "total_sales"),
            _columns(product="string", total_sales="decimal"),
            [(f"Product {number}", number) for number in range(45)],
        ).chart

        self.assertEqual(chart.notes, ("The 20 lowest of 45.",))
        self.assertEqual(
            [point.values[0] for point in chart.points],
            [float(number) for number in range(20)],
        )

    def test_bars_over_time_keep_the_last_ones(self) -> None:
        chart = _draw(
            "Show monthly sales as bars",
            _chart("bar", "month", "total_sales"),
            _BY_MONTH,
            [(date(2020 + number // 12, number % 12 + 1, 1), number) for number in range(36)],
            steps=_steps_per("month"),
        ).chart

        self.assertEqual(chart.notes, ("The last 20 of 36 months.",))
        self.assertEqual(
            (chart.points[0].x, chart.points[-1].x, len(chart.points)),
            ("2021-05", "2022-12", 20),
        )

    def test_a_long_line_shows_the_last_500_points_and_says_so(self) -> None:
        start = date(2024, 1, 1)
        columns = _columns(date="date", total_sales="decimal")
        days = [(start + timedelta(days=number), number) for number in range(600)]

        chart = _draw(
            "Show daily sales as a line chart",
            _chart("line", "date", "total_sales"),
            columns,
            days,
        ).chart

        self.assertEqual(chart.notes, ("The last 500 of 600 points.",))
        self.assertEqual(len(chart.points), 500)
        self.assertEqual(
            (chart.points[0].x, chart.points[0].values, chart.points[0].at),
            ("2024-04-10", (100.0,), 0),
        )
        self.assertEqual(chart.points[-1].values, (599.0,))

        # 89 days fit, and all of them are there. The page only gets 20 rows.
        short = _draw(
            "Show daily sales as a line chart",
            _chart("line", "date", "total_sales"),
            columns,
            days[:89],
        ).chart
        self.assertEqual((len(short.points), short.notes), (89, ()))

    def test_many_months_show_the_last_500(self) -> None:
        chart = _draw(
            "Show monthly sales as a line chart",
            _LINE,
            _BY_MONTH,
            [(date(1960, 1, 1), 1), (date(2025, 12, 1), 2)],
            steps=_steps_per("month"),
        ).chart

        self.assertEqual(chart.notes, ("The last 500 of 792 months.",))
        self.assertEqual(
            (chart.points[0].x, chart.points[-1].x, len(chart.points)),
            ("1984-05", "2025-12", 500),
        )

    def test_a_row_without_a_date_is_left_out_and_counted(self) -> None:
        rows = [(date(2025, 1, 1), 100), (None, 40), (date(2025, 2, 1), 50)]

        chart = _draw(
            "Show monthly sales",
            _LINE,
            _BY_MONTH,
            rows,
            steps=_steps_per("month"),
        ).chart

        self.assertEqual(_points(chart), [("2025-01", 100.0), ("2025-02", 50.0)])
        self.assertEqual(
            chart.notes,
            ("1 row has no month, so it isn't in the chart.",),
        )

    def test_bars_keep_one_group_without_a_name(self) -> None:
        chart = _draw(
            "Compare sales by region",
            _BARS,
            _BY_REGION,
            [("North", 100), (None, 40), ("South", 50)],
        ).chart

        self.assertEqual(
            _points(chart),
            [("North", 100.0), (None, 40.0), ("South", 50.0)],
        )
        # Spaces are no name either, so these two would be the same bar.
        self.assertEqual(
            _draw(
                "Chart sales by region",
                _BARS,
                _BY_REGION,
                [("North", 100), (None, 40), ("  ", 50)],
            ),
            ChartAnswer(reason="No chart, because several rows have no region."),
        )

    def test_only_columns_that_the_table_shows_are_drawn(self) -> None:
        could_not = ChartAnswer(
            reason="The chart couldn't be drawn. The table shows the numbers."
        )
        rows = [("North", 1, "a"), ("South", 2, "b")]
        columns = [
            *_BY_REGION,
            # A column without a name of its own. The table shows "c_0003" for it.
            PlanColumn(key="c_0003", label="c_0003", data_type="decimal"),
        ]

        for name, choice in {
            "a column that isn't there": _chart("bar", "area", "total_sales"),
            "a number that isn't there": _chart("bar", "region", "profit"),
            "no numbers": _chart("bar", "region"),
            "a name as the number": _chart("bar", "total_sales", "region"),
            "the same column twice": _chart("bar", "region", "region"),
            "a column without a name": _chart("bar", "region", "c_0003"),
            "a type that doesn't exist": _chart("sparkle", "region", "total_sales"),
        }.items():
            with self.subTest(name):
                self.assertEqual(
                    _draw("Chart sales by region", choice, columns, rows),
                    could_not,
                )
                self.assertEqual(
                    _draw("Show sales by region", choice, columns, rows),
                    _NO_REASON,
                )

    def test_a_column_is_found_by_its_key_or_by_its_label(self) -> None:
        for choice in (
            _chart("bar", "region", "total_sales"),
            _chart("Bar chart", "Region", "Total sales"),
            _chart("columns", " REGION ", "total-sales"),
        ):
            with self.subTest(choice):
                answer = _draw(
                    "Compare sales by region",
                    choice,
                    _BY_REGION,
                    [("North", 1), ("South", 2)],
                )

                self.assertEqual(_points(answer.chart), [("North", 1.0), ("South", 2.0)])

    def test_a_type_that_is_not_there_yet_is_explained(self) -> None:
        rows = [("North", 1), ("South", 2)]

        for question, kind, reason in (
            ("Show sales by region", "heat map", "Heatmaps aren't"),
            ("Show sales by region", "Heatmap", "Heatmaps aren't"),
            ("Show sales by region", "box_plot", "Box plots aren't"),
            ("Show sales by region", "bubble chart", "Bubble charts aren't"),
            ("Show sales by region", "radar", "Radar charts aren't"),
            ("Show sales by region", "treemap", "Treemaps aren't"),
            ("Show sales by region", "funnel", "Funnel charts aren't"),
            ("Show sales by region", "waterfall", "Waterfall charts aren't"),
            # The planner drew bars, but the question asks for something else.
            ("Show sales by region as a box plot", "bar", "Box plots aren't"),
            ("Show sales by region in a Bubble Chart", "bar", "Bubble charts aren't"),
            ("Show a tree map of the sales", "bar", "Treemaps aren't"),
            ("Show a Heat Map of the sales", None, "Heatmaps aren't"),
            # The types of P45 that need Python.
            ("Show sales by region", "correlation_matrix", "Correlation matrices aren't"),
            ("Show sales by region", "confusion matrix", "Confusion matrices aren't"),
            ("Show sales by region", "clusters", "Cluster charts aren't"),
            (
                "Show the correlation matrix of sales and costs",
                None,
                "Correlation matrices aren't",
            ),
            ("Draw a confusion matrix", "bar", "Confusion matrices aren't"),
            ("Show the regions in a cluster chart", "bar", "Cluster charts aren't"),
        ):
            with self.subTest(question=question, kind=kind):
                choice = _chart(kind, "region", "total_sales") if kind else None

                self.assertEqual(
                    _draw(question, choice, _BY_REGION, rows),
                    ChartAnswer(reason=f"{reason} available yet. {_AVAILABLE}"),
                )

    def test_a_word_of_the_sheet_is_no_type_of_chart(self) -> None:
        rows = [("North", 1), ("South", 2)]

        for question in (
            "Compare the sales of apple pie by region",
            "Show sales by area chart",
            "Show the sales per box in a chart",
            "Compare the sales per cluster in a chart",
            "Is there a correlation between sales and costs? Show a chart",
        ):
            with self.subTest(question):
                self.assertIsNotNone(_draw(question, _BARS, _BY_REGION, rows).chart)

    def test_no_chart_when_the_question_says_so(self) -> None:
        rows = [("North", 1), ("South", 2)]

        for question in (
            "Compare sales by region, no chart",
            "Compare sales by region without a chart",
            "Compare sales by region. No graphs please.",
            "Compare sales by region without any plot",
        ):
            with self.subTest(question):
                self.assertEqual(_draw(question, _BARS, _BY_REGION, rows), _NO_REASON)

    def test_the_question_decides_between_bars_and_a_line(self) -> None:
        rows = [(date(2025, 1, 1), 1), (date(2025, 2, 1), 2)]

        for question, choice, drawn in (
            ("Show monthly sales as a line chart", "bar", "line"),
            ("Show monthly sales as a line", "bar", "line"),
            ("Show monthly sales as a bar chart", "line", "bar"),
            ("Show monthly sales in a column chart", "line", "bar"),
            ("Show monthly sales as bars", "line", "bar"),
            # It names both, or none, so the planner decides.
            ("Is a bar chart or a line chart better here?", "bar", "bar"),
            ("How did sales change each month?", "line", "line"),
            ("Show the months as columns", "line", "line"),
        ):
            with self.subTest(question):
                chart = _draw(
                    question,
                    _chart(choice, "month", "total_sales"),
                    _BY_MONTH,
                    rows,
                    steps=_steps_per("month"),
                ).chart

                self.assertEqual(chart.type, drawn)

    def test_a_question_that_asks_for_a_chart_hears_why_there_is_none(self) -> None:
        could_not = ChartAnswer(
            reason="The chart couldn't be drawn. The table shows the numbers."
        )
        rows = [("North", 1), ("South", 2)]

        self.assertEqual(
            _draw("Show sales by region as a bar chart", None, _BY_REGION, rows),
            could_not,
        )
        self.assertEqual(
            _draw(
                "Plot the sales by region",
                {"type": "none", "x": None, "y": []},
                _BY_REGION,
                rows,
            ),
            could_not,
        )
        self.assertEqual(
            _draw("Show sales by region", None, _BY_REGION, rows),
            _NO_REASON,
        )

    def test_the_heading_comes_from_the_column_names(self) -> None:
        rows = [("North", 1), ("South", 2)]

        for columns, heading, unit in (
            (
                _columns(region="string", total_sales=("currency", "USD")),
                "Total sales (USD) by region",
                "USD",
            ),
            (
                _columns(region="string", total_sales=("percentage", "%")),
                "Total sales by region",
                "%",
            ),
            (
                [
                    PlanColumn(key="region", label="Sales Region:", data_type="string"),
                    PlanColumn(
                        key="total_sales",
                        label="Sales in USD",
                        data_type="currency",
                        unit="USD",
                    ),
                ],
                "Sales in USD by sales region",
                "USD",
            ),
        ):
            with self.subTest(heading):
                chart = _draw("Compare the regions", _BARS, columns, rows).chart

                self.assertEqual((chart.title, chart.value_unit), (heading, unit))

    def test_numbers_of_two_kinds_are_written_as_decimals(self) -> None:
        chart = _draw(
            "Compare the regions",
            _chart("bar", "region", "orders", "total_sales"),
            _columns(region="string", orders="integer", total_sales="decimal"),
            [("North", 3, 2600.5), ("South", 2, 1200)],
        ).chart

        self.assertEqual(chart.value_type, "decimal")


# ---------------------------------------------------------------- the plan's field


class ChartFieldTests(unittest.TestCase):
    """The planner's choice is only a wish, so nothing in it can refuse a plan."""

    def test_what_can_be_read_is_kept(self) -> None:
        for name, reply, expected in (
            (
                "as asked for",
                _chart("line", "month", "total_sales"),
                ("line", "month", ("total_sales",), None),
            ),
            (
                "one number without a list",
                {"type": " Bar ", "x": "region", "y": "total_sales"},
                ("Bar", "region", ("total_sales",), None),
            ),
            (
                "more than was asked for",
                {**_BARS, "title": "Sales!", "colors": ["red"], "series": "product"},
                ("bar", "region", ("total_sales",), "product"),
            ),
            (
                "odd values",
                {"type": "bar", "x": 7, "y": ["total_sales", None, 3, ""], "series": []},
                ("bar", None, ("total_sales",), None),
            ),
            (
                "a name that is far too long",
                {"type": "bar", "x": "x" * 500, "y": ["total_sales"]},
                ("bar", None, ("total_sales",), None),
            ),
        ):
            with self.subTest(name):
                chart = PlanChart.from_reply(reply)

                self.assertEqual(
                    (chart.type, chart.x, chart.y, chart.series),
                    expected,
                )

    def test_what_cannot_be_read_is_no_chart(self) -> None:
        for reply in (None, "a nice one, please", 7, ["bar"], {}, {"type": None}):
            with self.subTest(reply):
                self.assertIsNone(PlanChart.from_reply(reply))

    def test_a_mistake_in_the_chart_never_refuses_the_plan(self) -> None:
        plan = _totals(_SHEET_FOR_THE_AI, "Region")

        for chart in (
            "a nice one, please",
            {"type": ["pie"], "title": None},
            {"type": "bar", "x": {"column": "region"}, "y": 5},
            _chart("line", "no such column", "nor this one"),
        ):
            with self.subTest(chart):
                proposal = PlanProposal.model_validate({**plan, "chart": chart})

                self.assertEqual(len(proposal.steps), 1)

    def test_a_chart_written_as_a_step_moves_to_its_field(self) -> None:
        """As a step it would be the result, and the table would be lost."""

        plan = _totals(_SHEET_FOR_THE_AI, "Region")
        table = plan["steps"][-1]["output_alias"]
        drawn = {
            "kind": "generate_visualization",
            "step_id": "draw",
            "executor": "python",
            "input_alias": table,
            "output_alias": "sales_chart",
            "chart_type": "bar",
            "x_column": "c_0002",
            "y_columns": ["total_sales"],
            "expected_schema": [],
        }
        reply = {
            **plan,
            "steps": [*plan["steps"], drawn],
            "write_intents": [
                {
                    "kind": "create_artifact",
                    "intent_id": "save_chart",
                    "input_alias": "sales_chart",
                    "artifact_kind": "chart",
                    "filename_hint": "sales.png",
                }
            ],
            "expected_artifacts": [
                {
                    "alias": "sales_chart",
                    "kind": "chart",
                    "source_alias": "sales_chart",
                    "title": "Sales by region",
                }
            ],
        }

        proposal = PlanProposal.model_validate(
            _normalize_proposal_payload(reply, SimpleNamespace(input_datasets=()))
        )

        self.assertEqual([step.kind for step in proposal.steps], ["aggregate"])
        self.assertEqual((proposal.write_intents, proposal.expected_artifacts), ((), ()))
        self.assertEqual(
            (proposal.chart.type, proposal.chart.x, proposal.chart.y),
            ("bar", "c_0002", ("total_sales",)),
        )

        # The chart field wins if the planner wrote both.
        both = PlanProposal.model_validate(
            _normalize_proposal_payload(
                {**reply, "chart": _chart("line", "c_0002", "total_sales")},
                SimpleNamespace(input_datasets=()),
            )
        )
        self.assertEqual(both.chart.type, "line")

    def test_the_planner_is_told_about_the_chart_field(self) -> None:
        contract = _planner_output_contract()

        self.assertIn("chart", contract["properties"])
        self.assertEqual(
            sorted(contract["$defs"]["PlanChart"]["properties"]),
            ["series", "type", "x", "y"],
        )
        # The chart step stays hidden: it would become the result.
        self.assertNotIn("VisualizationStep", contract["$defs"])
        self.assertIn(
            '{"type": "bar", "line", "area", "pie",\n"scatter" or "histogram"',
            PLANNER_SYSTEM_PROMPT,
        )
        self.assertNotIn("does not provide Python, charts", PLANNER_SYSTEM_PROMPT)
        # P45 changed what the planner is told, so its plans have a new version.
        self.assertGreaterEqual(
            tuple(int(part) for part in PLANNER_PROMPT_VERSION.split(".")),
            (2, 10, 0),
        )


# ----------------------------------------------------------------------- the route


_REGION_ROWS = (("North", 2600), ("South", 1200), ("East", 1600))


class _Plans:
    """Stands in for the planning service: the plan of the run, or none."""

    def __init__(self, plan: AnalysisPlan | None) -> None:
        self._plan = plan

    async def get_current_plan(self, *, user_id: str, run_id: str) -> AnalysisPlan:
        if self._plan is None:
            raise AnalysisPlanNotFoundError("analysis plan not found")
        return self._plan


class _Results:
    """Stands in for the saved result: its rows, or the error of reading them."""

    def __init__(self, rows: Sequence[Sequence[Any]] | Exception) -> None:
        self._rows = rows
        self.reads = 0

    async def read(self, execution: Any) -> Any:
        self.reads += 1
        if isinstance(self._rows, Exception):
            raise self._rows
        return SimpleNamespace(
            columns=execution.result_columns,
            row_count=len(self._rows),
            rows=iter(self._rows),
        )


class ChartRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.repository = InMemoryExecutionRepository()
        self.run_id = str(uuid4())
        started = await self.repository.start(
            execution=await self.repository.reserve(_execution(run_id=self.run_id)),
            worker_id="worker-1",
            fencing_token=1,
        )
        self.execution = await self.repository.publish(
            execution=started,
            content_hash="f" * 64,
            columns=tuple(_BY_REGION),
            artifacts=_artifacts(),
            metrics=ExecutionMetrics(output_rows=3, output_columns=2),
        )

    def _ask(
        self,
        *,
        question: str = "Compare sales by region",
        chart: object = _BARS,
        rows: Sequence[Sequence[Any]] | Exception = _REGION_ROWS,
        prompt_version: str = PLANNER_PROMPT_VERSION,
        plan: bool = True,
        steps: Sequence[PlanStep] | None = None,
        notes: Sequence[dict[str, str]] = (),
        status: AnalysisRunStatus = AnalysisRunStatus.SUCCEEDED,
        user_id: str = "user-1",
        run_id: str | None = None,
        execution_id: str | None = None,
    ) -> tuple[Any, _Results]:
        run = _run(
            run_id=self.run_id,
            execution_id=execution_id or self.execution.execution_id,
        )
        run = run.model_copy(
            update={
                "prompt": question,
                "status": status,
                "warnings_summary": tuple(
                    RunIssueSummary.model_validate(note) for note in notes
                ),
            }
        )
        results = _Results(rows)
        app = FastAPI()
        app.include_router(router)
        app.state.analysis_run_service = _FakeRunService(run)
        app.state.analysis_execution_reader = ExecutionReadService(
            repository=self.repository,
            result_reader=results,
        )
        app.state.analysis_planning_service = _Plans(
            _any_plan().model_copy(
                update={
                    "chart": PlanChart.from_reply(chart),
                    "prompt_version": prompt_version,
                    # The steps of the plan say whether numbers are totals (P45).
                    **({} if steps is None else {"steps": tuple(steps)}),
                }
            )
            if plan
            else None
        )
        app.dependency_overrides[current_user_id] = lambda: user_id
        app.dependency_overrides[verify_internal_secret] = lambda: None
        with TestClient(app) as client:
            response = client.get(
                f"/analysis/runs/{run_id or self.run_id}/execution/chart"
            )
        return response, results

    def test_the_chart_comes_with_the_result_it_was_drawn_from(self) -> None:
        response, _ = self._ask()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        body = response.json()
        self.assertEqual(
            (body["execution_id"], body["content_hash"], body["reason"]),
            (self.execution.execution_id, "f" * 64, None),
        )
        self.assertEqual(
            body["chart"],
            {
                "type": "bar",
                "title": "Total sales by region",
                "x_label": "Region",
                "x_type": "string",
                "value_type": "decimal",
                "value_unit": None,
                "series": [{"name": "Total sales", "data_type": None}],
                "points": [
                    {"x": "North", "at": 0.0, "values": [2600.0]},
                    {"x": "South", "at": 1.0, "values": [1200.0]},
                    {"x": "East", "at": 2.0, "values": [1600.0]},
                ],
                "notes": [],
            },
        )

    def test_an_answer_from_before_charts_has_none_and_says_nothing(self) -> None:
        """Its plan has no chart, and nothing was left out of it."""

        for prompt_version in ("2.7.0", "1.0", "test"):
            with self.subTest(prompt_version):
                response, results = self._ask(
                    question="Show sales by region as a bar chart",
                    chart=None,
                    prompt_version=prompt_version,
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    (response.json()["chart"], response.json()["reason"]),
                    (None, None),
                )
                self.assertEqual(results.reads, 0)

    def test_an_answer_from_before_pies_shows_its_pie_now(self) -> None:
        """The chart is worked out again each time, with the rules of today (P45).

        With versions 2.8.0 and 2.9.0 of its rules, Gemini wrote "pie" so that the
        user could be told that pies weren't there yet. Such an answer has all that a
        pie needs: the totals of every region.
        """

        totals = PlanProposal.model_validate(_totals(_SHEET_FOR_THE_AI, "Region"))
        for prompt_version in ("2.8.0", "2.9.0"):
            with self.subTest(prompt_version):
                response, _ = self._ask(
                    question="Show sales by region as a pie chart",
                    chart=_chart("pie", "region", "total_sales"),
                    prompt_version=prompt_version,
                    steps=totals.steps,
                )

                body = response.json()
                self.assertEqual(body["reason"], None)
                self.assertEqual(
                    (body["chart"]["type"], body["chart"]["total"]),
                    ("pie", 5400.0),
                )
                self.assertEqual(
                    [
                        (point["x"], point["values"], point["share"])
                        for point in body["chart"]["points"]
                    ],
                    # 48.148, 29.630 and 22.222 percent, rounded so that they make 100.
                    [
                        ("North", [2600.0], 48.2),
                        ("East", [1600.0], 29.6),
                        ("South", [1200.0], 22.2),
                    ],
                )

    def test_a_plan_that_cannot_be_found_only_costs_the_chart(self) -> None:
        response, _ = self._ask(plan=False)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["chart"], None)

    def test_a_mistake_while_drawing_only_costs_the_chart(self) -> None:
        for rows in (
            RuntimeError("the rows can't be read"),
            # A number column that holds a word.
            (("North", "many"), ("South", 3)),
            # A row that is too short.
            (("North",), ("South",)),
        ):
            with self.subTest(rows=rows):
                response, _ = self._ask(
                    question="Show sales by region as a bar chart",
                    rows=rows,
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    (response.json()["chart"], response.json()["reason"]),
                    (None, None),
                )

    def test_no_rows_are_read_for_an_answer_without_a_chart(self) -> None:
        for question, chart in (
            ("Compare sales by region", None),
            ("Compare sales by region, no chart", _BARS),
            ("Compare sales by region", _chart("heatmap", "region", "total_sales")),
            ("Compare sales by region", _chart("bar", "area", "total_sales")),
        ):
            with self.subTest(question=question, chart=chart):
                response, results = self._ask(question=question, chart=chart)

                self.assertEqual(response.json()["chart"], None)
                self.assertEqual(results.reads, 0)

    def test_mixed_currencies_are_read_from_the_runs_notes(self) -> None:
        response, results = self._ask(
            question="Show sales by region as a bar chart",
            notes=[{"code": "mixed_units", "message": "Sales has € and $."}],
        )

        self.assertEqual(
            response.json()["reason"],
            "No chart, because a column has amounts in different currencies.",
        )
        self.assertEqual((response.json()["chart"], results.reads), (None, 0))

    def test_a_run_that_is_not_finished_has_no_chart_yet(self) -> None:
        """Its notes aren't complete, and one of them can be about mixed currencies."""

        response, results = self._ask(status=AnalysisRunStatus.ACTIVE)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            (response.json()["chart"], response.json()["reason"], results.reads),
            (None, None, 0),
        )

    def test_a_result_that_is_gone_is_a_conflict(self) -> None:
        response, _ = self._ask(rows=ResultUnavailableError("the file is gone"))

        self.assertEqual(response.status_code, 409)

    def test_another_user_finds_nothing(self) -> None:
        response, results = self._ask(user_id="user-2")

        self.assertEqual((response.status_code, results.reads), (404, 0))

    async def test_a_calculation_without_a_result_has_no_chart_yet(self) -> None:
        waiting = await self.repository.reserve(
            _execution(run_id=self.run_id, execution_key="7" * 64)
        )

        response, results = self._ask(execution_id=waiting.execution_id)

        self.assertEqual((response.status_code, results.reads), (409, 0))

    def test_a_malformed_run_id_is_rejected(self) -> None:
        response, _ = self._ask(run_id="not-a-uuid")

        self.assertEqual(response.status_code, 422)


# ------------------------------------------------------------------ the whole path


def _day(month: int, day: int, year: int = 2025) -> int:
    """Return a date as the page sends it: the number that Excel stores."""

    return (date(year, month, day) - date(1899, 12, 30)).days


_SALES = (
    ("Date", "Region", "Product", "Sales", "Costs"),
    (_day(1, 6), "North", "Laptop", 1200, 700),
    (_day(1, 20), "South", "Phone", 800, 500),
    (_day(2, 3), "East", "Tablet", 300, 200),
    (_day(2, 17), "North", "Phone", 900, 450),
    # Nothing was sold in March.
    (_day(4, 7), "West", "Laptop", 1100, 800),
    (_day(4, 21), "South", "Tablet", 400, 250),
    (_day(5, 5), "East", "Laptop", 1300, 900),
    (_day(5, 19), "North", "Tablet", 500, 300),
)
# The only sale of West has no amount yet, and one sale has no region.
_UNFINISHED = (
    ("Date", "Region", "Sales"),
    (_day(1, 6), "North", 1200),
    (_day(1, 20), "South", 800),
    (_day(2, 3), "West", None),
    (_day(2, 17), None, 250),
    (None, "South", 40),
)
_PROFIT = (
    ("Region", "Profit"),
    ("North", 300),
    ("South", -120.5),
    ("East", -40),
    ("South", -30),
)
_TWO_CURRENCIES = (
    ("Region", "Sales"),
    ("North", "€200"),
    # This cell shows $100.
    ("South", (100, "$#,##0")),
    ("North", 50),
)
_LONG_NAME = "Wireless noise-cancelling over-ear headphones, second generation, model"
_MANY_PRODUCTS = (
    ("Product", "Region", "Sales"),
    *(
        (f"{_LONG_NAME} {number:02d}", "North", 100 + (number * 7) % 45)
        for number in range(45)
    ),
)
_FIRST_DAY = date(2024, 1, 1)


def _days(count: int) -> tuple[tuple[Any, ...], ...]:
    """Return a sheet with one sale on each day."""

    first = (_FIRST_DAY - date(1899, 12, 30)).days
    return (
        ("Date", "Region", "Sales"),
        *((first + number, "North", 10 + number % 17) for number in range(count)),
    )


def _by_region(chart: object = "bars") -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Reply with the sales per region and this chart. "bars" is the right one."""

    def reply(context: dict[str, Any]) -> dict[str, Any]:
        plan = _totals(context["input_datasets"][0], "Region")
        right = _chart("bar", _key_of(plan, "Region"), "total_sales")
        return {**plan, "chart": right if chart == "bars" else chart}

    return reply


def _by_month(
    kind: str | None,
    *,
    per: str = "month",
    typed: str = "date",
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def reply(context: dict[str, Any]) -> dict[str, Any]:
        plan = _totals(context["input_datasets"][0], per=per, typed=typed)
        return {**plan, "chart": kind and _chart(kind, per, "total_sales")}

    return reply


def _as_real_gemini(context: dict[str, Any]) -> dict[str, Any]:
    """The plan that real Gemini made for "Show monthly sales as a line chart"."""

    plan = _totals(context["input_datasets"][0], per="month", cast_to="period")
    return {**plan, "chart": _chart("line", "month", "total_sales")}


def _by_day(context: dict[str, Any]) -> dict[str, Any]:
    plan = _totals(context["input_datasets"][0], "Date")
    return {**plan, "chart": _chart("line", _key_of(plan, "Date"), "total_sales")}


def _by_product(context: dict[str, Any]) -> dict[str, Any]:
    plan = _totals(context["input_datasets"][0], "Product")
    return {**plan, "chart": _chart("bar", _key_of(plan, "Product"), "total_sales")}


def _sales_and_costs(context: dict[str, Any]) -> dict[str, Any]:
    plan = _totals(context["input_datasets"][0], "Region", numbers=("Sales", "Costs"))
    region = _key_of(plan, "Region")
    return {**plan, "chart": _chart("bar", region, "total_sales", "total_costs")}


def _by_region_and_product(context: dict[str, Any]) -> dict[str, Any]:
    plan = _totals(context["input_datasets"][0], "Region", "Product")
    return {
        **plan,
        "chart": _chart(
            "bar",
            _key_of(plan, "Region"),
            "total_sales",
            series=_key_of(plan, "Product"),
        ),
    }


def _profit_by_region(context: dict[str, Any]) -> dict[str, Any]:
    plan = _totals(context["input_datasets"][0], "Region", numbers=("Profit",))
    return {**plan, "chart": _chart("bar", _key_of(plan, "Region"), "total_profit")}


def _one_number(context: dict[str, Any]) -> dict[str, Any]:
    return {**_totals(context["input_datasets"][0]), "chart": None}


def _a_list(context: dict[str, Any]) -> dict[str, Any]:
    plan = _rows_from_north(context["input_datasets"][0])
    # A planner that draws a list anyway. Two orders are from the same region.
    return {**plan, "chart": _chart("bar", _key_of(plan, "Region"), _key_of(plan, "Sales"))}


def _as_a_step(context: dict[str, Any]) -> dict[str, Any]:
    """Write the chart as a step, the way the plan format once wanted it."""

    plan = _totals(context["input_datasets"][0], "Region")
    table = plan["steps"][-1]
    return {
        **plan,
        "steps": [
            *plan["steps"],
            {
                "kind": "generate_visualization",
                "step_id": "draw_the_chart",
                "executor": "python",
                "input_alias": table["output_alias"],
                "output_alias": "sales_chart",
                "chart_type": "bar",
                "x_column": _key_of(plan, "Region"),
                "y_columns": ["total_sales"],
                "expected_schema": [],
                "estimate": table["estimate"],
            },
        ],
        "expected_artifacts": [
            {
                "alias": "sales_chart",
                "kind": "chart",
                "source_alias": "sales_chart",
                "title": "Sales by region",
            }
        ],
    }


def _with_a_write(context: dict[str, Any]) -> dict[str, Any]:
    """Real Gemini adds a write to about half of its plans, also in Edit mode."""

    plan = _plan_for(context)
    return {**plan, "chart": _chart("bar", _key_of(plan, "Region"), "total_sales")}


_REGIONS = "Compare sales by region"
_MONTHS_AS_A_LINE = "Show monthly sales as a line chart"
# What the scripted planner replies to each question.
_REPLIES: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    # The six questions of P22.
    _MONTHS_AS_A_LINE: _by_month("line"),
    "How did sales change each month?": _by_month("line"),
    _REGIONS: _by_region(),
    "What are the total sales?": _one_number,
    "Show all orders from North": _a_list,
    # The planner overlooks the last three words.
    f"{_REGIONS}, no chart": _by_region(),
    # More than one number, and more than fits.
    "Compare sales and costs by region": _sales_and_costs,
    "Compare sales by region and product": _by_region_and_product,
    "Compare sales by product": _by_product,
    "Show daily sales as a line chart": _by_day,
    "Compare profit by region": _profit_by_region,
    "Show sales per quarter as a line chart": _by_month(
        "line",
        per="quarter",
        typed="period",
    ),
    "Show sales by region as a line chart": _by_region(
        {"type": "line", "x": "Region", "y": ["Total sales"]}
    ),
    "Show sales by region as a bar chart": _by_region(),
    "Show the sales of each month as a line chart": _as_real_gemini,
    # The same calculation, first as bars.
    "Show monthly sales as a bar chart": _by_month("bar"),
    # The planner's mistakes.
    f"{_REGIONS} (a column that isn't there)": _by_region(
        _chart("bar", "area", "total_sales")
    ),
    f"{_REGIONS} (a type for later)": _by_region(
        {"type": "heatmap", "x": "Region", "y": ["total_sales"], "title": "Sales!"}
    ),
    f"{_REGIONS} (nonsense)": _by_region("a nice one, please"),
    f"{_REGIONS} (odd values)": _by_region(
        {"type": ["bar"], "x": 7, "y": {"column": "total_sales"}, "title": None}
    ),
    f"{_REGIONS} (an unknown type)": _by_region(
        _chart("sparkle", "Region", "total_sales")
    ),
    f"{_REGIONS} (names as the numbers)": _by_region(
        _chart("bar", "total_sales", "Region")
    ),
    f"{_REGIONS} (written as a step)": _as_a_step,
    "Show sales by region in a chart (the planner sends none)": _by_region(None),
    "Show monthly sales as a line chart (the planner sends bars)": _by_month("bar"),
    "Put the total sales by region next to the current table": _with_a_write,
}


def _scripted_planner(question: dict[str, Any]) -> dict[str, Any]:
    if "planning_context" not in question:
        return _well_behaved_model(question)
    return _REPLIES[question["planning_context"]["prompt"]](question["planning_context"])


_MISTAKES = (
    "a column that isn't there",
    "a type for later",
    "nonsense",
    "odd values",
    "an unknown type",
    "names as the numbers",
    "written as a step",
)
_QUESTIONS = {
    "line, as asked": Question(_MONTHS_AS_A_LINE, _SALES, date_columns=("Date",)),
    "line, the AI's choice": Question(
        "How did sales change each month?",
        _SALES,
        date_columns=("Date",),
    ),
    "bars, the AI's choice": Question(_REGIONS, _SALES, date_columns=("Date",)),
    "one number": Question(
        "What are the total sales?",
        _SALES,
        date_columns=("Date",),
    ),
    "a list": Question("Show all orders from North", _SALES, date_columns=("Date",)),
    "no chart, as asked": Question(
        f"{_REGIONS}, no chart",
        _SALES,
        date_columns=("Date",),
    ),
    "two numbers": Question(
        "Compare sales and costs by region",
        _SALES,
        date_columns=("Date",),
    ),
    "split by product": Question(
        "Compare sales by region and product",
        _SALES,
        date_columns=("Date",),
    ),
    "45 products": Question("Compare sales by product", _MANY_PRODUCTS),
    "89 days": Question(
        "Show daily sales as a line chart",
        _days(89),
        date_columns=("Date",),
    ),
    "600 days": Question(
        "Show daily sales as a line chart",
        _days(600),
        date_columns=("Date",),
    ),
    "an empty value": Question(_REGIONS, _UNFINISHED, date_columns=("Date",)),
    "a sale without a date": Question(
        _MONTHS_AS_A_LINE,
        _UNFINISHED,
        date_columns=("Date",),
    ),
    "negative numbers": Question("Compare profit by region", _PROFIT),
    "two currencies": Question(_REGIONS, _TWO_CURRENCIES),
    "two currencies, chart asked for": Question(
        "Show sales by region as a bar chart",
        _TWO_CURRENCIES,
    ),
    "per quarter": Question(
        "Show sales per quarter as a line chart",
        _SALES,
        date_columns=("Date",),
    ),
    "a line over names": Question(
        "Show sales by region as a line chart",
        _SALES,
        date_columns=("Date",),
    ),
    "as real Gemini wrote it": Question(
        "Show the sales of each month as a line chart",
        _SALES,
        date_columns=("Date",),
    ),
    # Asked about the same workbook, so the second one uses the first one's result.
    "bars first": Question(
        "Show monthly sales as a bar chart",
        _SALES,
        date_columns=("Date",),
        workbook="asked-twice",
    ),
    "then a line": Question(
        _MONTHS_AS_A_LINE,
        _SALES,
        date_columns=("Date",),
        workbook="asked-twice",
    ),
    "edit mode": Question(
        "Put the total sales by region next to the current table",
        _SALES,
        mode="edit",
        date_columns=("Date",),
    ),
    "the planner sends none": Question(
        "Show sales by region in a chart (the planner sends none)",
        _SALES,
        date_columns=("Date",),
    ),
    "the planner sends bars": Question(
        "Show monthly sales as a line chart (the planner sends bars)",
        _SALES,
        date_columns=("Date",),
    ),
    **{
        mistake: Question(f"{_REGIONS} ({mistake})", _SALES, date_columns=("Date",))
        for mistake in _MISTAKES
    },
}


def _sum_by(
    sheet: Sequence[Sequence[Any]],
    group: str,
    number: str = "Sales",
    *,
    month: bool = False,
) -> dict[Any, float | None]:
    """Add up a column per group, apart from the backend. No number at all is None."""

    names, *rows = sheet
    at, value_at = names.index(group), names.index(number)
    totals: dict[Any, float | None] = defaultdict(lambda: None)
    for row in rows:
        key = row[at]
        if month and key is not None:
            key = f"{date(1899, 12, 30) + timedelta(days=key):%Y-%m}"
        if row[value_at] is None:
            totals[key] = totals[key]
        else:
            totals[key] = (totals[key] or 0) + row[value_at]
    return dict(totals)


class WholeChartPathTests(unittest.TestCase):
    """The page's request, the real backend and MongoDB, and the chart of the answer."""

    answers: dict[str, dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.answers = ask_the_backend(_QUESTIONS, _scripted_planner)

    def _chart(self, name: str) -> dict[str, Any]:
        """Return the chart of an answer whose table is there as well."""

        rows_of(self.answers[name])
        chart = self.answers[name]["chart"]["chart"]
        self.assertIsNotNone(chart, self.answers[name]["chart"])
        return chart

    def _points(self, name: str) -> dict[Any, list[float | None]]:
        return {point["x"]: point["values"] for point in self._chart(name)["points"]}

    def _assert_no_chart(self, name: str, reason: str | None = None) -> None:
        answer = self.answers[name]["chart"]

        self.assertEqual((answer["chart"], answer["reason"]), (None, reason))

    def test_the_six_questions_of_p22(self) -> None:
        by_month = _sum_by(_SALES, "Date", month=True)
        by_region = _sum_by(_SALES, "Region")

        for name in ("line, as asked", "line, the AI's choice"):
            with self.subTest(name):
                chart = self._chart(name)

                self.assertEqual(
                    (chart["type"], chart["title"], chart["x_type"], chart["notes"]),
                    ("line", "Total sales by month", "period", []),
                )
                self.assertEqual(
                    self._points(name),
                    {
                        "2025-01": [by_month["2025-01"]],
                        "2025-02": [by_month["2025-02"]],
                        # A month without orders isn't in the table at all.
                        "2025-03": [None],
                        "2025-04": [by_month["2025-04"]],
                        "2025-05": [by_month["2025-05"]],
                    },
                )
                self.assertEqual(len(rows_of(self.answers[name])), 4)
        with self.subTest("bars, the AI's choice"):
            chart = self._chart("bars, the AI's choice")

            self.assertEqual(
                (chart["type"], chart["title"], chart["x_type"], chart["notes"]),
                ("bar", "Total sales by region", "string", []),
            )
            self.assertEqual(
                self._points("bars, the AI's choice"),
                {region: [total] for region, total in by_region.items()},
            )
        for name, rows in (("one number", 1), ("a list", 3), ("no chart, as asked", 4)):
            with self.subTest(name):
                self.assertEqual(len(rows_of(self.answers[name])), rows)
                self._assert_no_chart(name)

    def test_whatever_is_wrong_with_the_chart_the_answer_stays(self) -> None:
        """The most important one: a chart is only a wish of the planner."""

        right = self.answers["bars, the AI's choice"]
        sentence = sentence_of(right["result"]["preview"])
        self.assertEqual(sentence, "North has the highest total sales: 2,600.")

        for name in (*_MISTAKES, "the planner sends none", "no chart, as asked"):
            with self.subTest(name):
                answer = self.answers[name]

                self.assertEqual(rows_of(answer), rows_of(right))
                self.assertEqual(sentence_of(answer["result"]["preview"]), sentence)
                self.assertEqual(notes_of(answer), {})
                self.assertEqual(
                    [column["key"] for column in answer["execution"]["result_columns"]],
                    [column["key"] for column in right["execution"]["result_columns"]],
                )

    def test_a_mistake_in_the_chart_gives_no_chart(self) -> None:
        for name in (
            "a column that isn't there",
            "nonsense",
            "odd values",
            "an unknown type",
            "names as the numbers",
        ):
            with self.subTest(name):
                self._assert_no_chart(name)
        self._assert_no_chart(
            "a type for later",
            f"Heatmaps aren't available yet. {_AVAILABLE}",
        )
        self._assert_no_chart(
            "the planner sends none",
            "The chart couldn't be drawn. The table shows the numbers.",
        )

    def test_a_chart_written_as_a_step_is_still_drawn(self) -> None:
        """As a step it would have been the result, without a table."""

        answer = self.answers["written as a step"]

        self.assertEqual(
            [step["kind"] for step in answer["plan"]["steps"]],
            ["aggregate"],
        )
        self.assertEqual(answer["plan"]["expected_artifacts"], [])
        self.assertEqual(
            self._points("written as a step"),
            self._points("bars, the AI's choice"),
        )

    def test_no_plan_waits_for_approval_because_of_its_chart(self) -> None:
        for name, answer in self.answers.items():
            with self.subTest(name):
                self.assertEqual(
                    answer["plan"]["approval_policy"]["plan_approval_required"],
                    False,
                )
                self.assertEqual(answer["run"]["status"], "succeeded")
                self.assertEqual(
                    answer["plan"]["prompt_version"],
                    PLANNER_PROMPT_VERSION,
                )

    def test_two_numbers_per_region(self) -> None:
        chart = self._chart("two numbers")
        costs = _sum_by(_SALES, "Region", "Costs")

        self.assertEqual(
            [series["name"] for series in chart["series"]],
            ["Total sales", "Total costs"],
        )
        self.assertEqual(chart["title"], "Total sales and total costs by region")
        self.assertEqual(
            self._points("two numbers"),
            {
                region: [total, costs[region]]
                for region, total in _sum_by(_SALES, "Region").items()
            },
        )

    def test_sales_by_region_and_product(self) -> None:
        chart = self._chart("split by product")
        names, *rows = _SALES
        expected: dict[str, dict[str, float]] = defaultdict(dict)
        for row in rows:
            sale = dict(zip(names, row))
            by_product = expected[sale["Region"]]
            by_product[sale["Product"]] = (
                by_product.get(sale["Product"], 0) + sale["Sales"]
            )

        products = [series["name"] for series in chart["series"]]
        self.assertEqual(sorted(products), ["Laptop", "Phone", "Tablet"])
        self.assertEqual(chart["title"], "Total sales by region and product")
        self.assertEqual(
            {
                region: dict(zip(products, values))
                for region, values in self._points("split by product").items()
            },
            {
                region: {product: by_product.get(product) for product in products}
                for region, by_product in expected.items()
            },
        )

    def test_more_bars_than_fit_show_the_highest_and_say_so(self) -> None:
        chart = self._chart("45 products")
        by_product = _sum_by(_MANY_PRODUCTS, "Product")
        highest = sorted(by_product.items(), key=lambda item: -item[1])[:20]

        self.assertEqual(chart["notes"], ["The 20 highest of 45."])
        self.assertEqual(
            [(point["x"], point["values"]) for point in chart["points"]],
            [(product, [total]) for product, total in highest],
        )
        # A long name arrives whole. The page decides how to show it.
        self.assertTrue(
            all(point["x"].startswith(_LONG_NAME) for point in chart["points"])
        )

    def test_a_line_uses_the_whole_result_and_not_only_the_first_rows(self) -> None:
        """The page gets 20 rows, so a chart of them would stop after 20 days."""

        answer = self.answers["89 days"]
        chart = self._chart("89 days")

        self.assertEqual(answer["result"]["preview"]["preview_row_count"], 20)
        self.assertEqual(answer["result"]["preview"]["row_count"], 89)
        self.assertEqual((chart["type"], chart["x_type"], chart["notes"]), ("line", "date", []))
        self.assertEqual(
            [(point["x"], point["at"], point["values"]) for point in chart["points"]],
            [
                (str(_FIRST_DAY + timedelta(days=number)), number, [10 + number % 17])
                for number in range(89)
            ],
        )

    def test_a_line_with_more_than_500_points_says_what_it_shows(self) -> None:
        chart = self._chart("600 days")

        self.assertEqual(chart["notes"], ["The last 500 of 600 points."])
        self.assertEqual(
            [(point["x"], point["values"]) for point in chart["points"]],
            [
                (str(_FIRST_DAY + timedelta(days=number)), [10 + number % 17])
                for number in range(100, 600)
            ],
        )

    def test_an_empty_value_is_a_gap(self) -> None:
        points = self._points("an empty value")

        self.assertEqual(points["West"], [None])
        self.assertEqual(
            points,
            {
                region: [total]
                for region, total in _sum_by(_UNFINISHED, "Region").items()
            },
        )
        # One group has no name. The table shows it as well.
        self.assertIn(None, points)

    def test_a_sale_without_a_date_is_left_out_and_counted(self) -> None:
        chart = self._chart("a sale without a date")
        by_month = _sum_by(_UNFINISHED, "Date", month=True)

        self.assertEqual(
            self._points("a sale without a date"),
            {"2025-01": [by_month["2025-01"]], "2025-02": [by_month["2025-02"]]},
        )
        self.assertEqual(
            chart["notes"],
            ["1 row has no month, so it isn't in the chart."],
        )

    def test_negative_numbers(self) -> None:
        self.assertEqual(
            self._points("negative numbers"),
            {"North": [300], "South": [-150.5], "East": [-40]},
        )

    def test_two_currencies_get_no_chart_and_no_sentence(self) -> None:
        for name, reason in (
            ("two currencies", None),
            (
                "two currencies, chart asked for",
                "No chart, because a column has amounts in different currencies.",
            ),
        ):
            with self.subTest(name):
                answer = self.answers[name]

                self.assertEqual(rows_of(answer), [["North", 250], ["South", 100]])
                self.assertEqual(sentence_of(answer["result"]["preview"]), "")
                self.assertIn("mixed_units", notes_of(answer))
                self._assert_no_chart(name, reason)

    def test_the_plan_that_real_gemini_made_shows_the_gap(self) -> None:
        """It wrote the month as a label, "2025-01", and sorted the months."""

        name = "as real Gemini wrote it"
        by_month = _sum_by(_SALES, "Date", month=True)
        chart = self._chart(name)

        self.assertEqual(
            rows_of(self.answers[name]),
            [[month, total] for month, total in sorted(by_month.items())],
        )
        self.assertEqual(
            (chart["type"], chart["title"], chart["x_type"], chart["notes"]),
            ("line", "Total sales by month", "period", []),
        )
        self.assertEqual(
            self._points(name),
            {**{month: [total] for month, total in by_month.items()}, "2025-03": [None]},
        )
        self.assertEqual(
            sentence_of(self.answers[name]["result"]["preview"]),
            "Jan 2025 has the highest total sales: 2,000.",
        )

    def test_a_quarter_is_written_as_its_label(self) -> None:
        chart = self._chart("per quarter")

        self.assertEqual(
            self._points("per quarter"),
            {"2025 Q1": [3200], "2025 Q2": [3300]},
        )
        self.assertEqual((chart["type"], chart["x_type"]), ("line", "period"))

    def test_a_line_over_names_is_shown_as_bars(self) -> None:
        chart = self._chart("a line over names")

        self.assertEqual(chart["type"], "bar")
        self.assertEqual(
            chart["notes"],
            ["Shown as bars: a line needs dates or numbers along the bottom."],
        )

    def test_the_question_wins_over_the_planner(self) -> None:
        self.assertEqual(self._chart("the planner sends bars")["type"], "line")

    def test_a_reused_calculation_gets_the_chart_of_its_own_question(self) -> None:
        """The saved result still names the plan of the first question."""

        first, second = self.answers["bars first"], self.answers["then a line"]

        self.assertEqual(
            first["execution"]["execution_id"],
            second["execution"]["execution_id"],
        )
        self.assertNotEqual(first["plan"]["plan_id"], second["plan"]["plan_id"])
        self.assertEqual(self._chart("bars first")["type"], "bar")
        self.assertEqual(self._chart("then a line")["type"], "line")
        self.assertEqual(self._points("bars first"), self._points("then a line"))

    def test_edit_mode_shows_the_chart_under_the_result(self) -> None:
        answer = self.answers["edit mode"]

        self.assertEqual(answer["run"]["mode"], "edit")
        self.assertIn("sheet_not_changed", notes_of(answer))
        self.assertEqual(
            self._points("edit mode"),
            self._points("bars, the AI's choice"),
        )

    def test_a_plan_from_before_charts_can_still_be_read(self) -> None:
        """A saved answer has no chart field, and its hash was made without one.

        A plan is refused when its content doesn't match its hash. So the hash can't
        cover the chart: it changes what is drawn, and never what is calculated.
        """

        saved = dict(self.answers["bars, the AI's choice"]["plan"])
        as_bars = AnalysisPlan.model_validate(saved)
        as_a_line = AnalysisPlan.model_validate(
            {**saved, "chart": {**saved["chart"], "type": "line"}}
        )
        del saved["chart"]

        old = AnalysisPlan.model_validate(saved)

        self.assertIsNone(old.chart)
        self.assertEqual((as_bars.chart.type, as_a_line.chart.type), ("bar", "line"))
        self.assertEqual(
            {old.plan_hash, as_bars.plan_hash, as_a_line.plan_hash},
            {saved["plan_hash"]},
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
