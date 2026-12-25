"""Check the chart that the planner chose, and fill it from the finished result.

The planner only says "a line, the month along the bottom, the total sales". Normal code
decides whether that makes a chart at all, and takes every number from the full result.
The page can't do that: it only gets the first 20 rows. This is P22 in
docs/known-problems.md. P45 adds areas, pies, scatter charts and histograms.

A wrong chart is worse than none. So a chart is left out rather than guessed, and when
not everything fits, a note says what is shown. A type that doesn't fit the numbers is
drawn as the one that does: a pie of averages becomes bars, and the note says why.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from itertools import pairwise
from operator import itemgetter
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    SerializerFunctionWrapHandler,
    model_serializer,
)

from ...models.expressions import CastExpression, DateTruncExpression
from ...models.plans import (
    AggregateStep,
    DeduplicateStep,
    DeriveColumnStep,
    FillMissingStep,
    FilterRowsStep,
    PivotStep,
    PlanChart,
    PlanColumn,
    PlanDataType,
    PlanStep,
    RenameColumnsStep,
    SelectColumnsStep,
    SortRowsStep,
    TopRowsStep,
    step_input_aliases,
)
from .previews import shown_value
from .sentences import column_name
from .table_facts import clean_label, clear_columns, names_a_row


MAX_LINE_POINTS = 500
MAX_BAR_GROUPS = 20
# Two numbers per group make two bars. More than this is too long to read.
MAX_BARS = 40
MAX_COLORS = 5
# In a scatter chart, any two colors can lie next to each other. Only the first three
# of the page's colors passed the check for that.
MAX_SCATTER_COLORS = 3
# A pie has one color for each slice. With more names, the smallest are added up.
MAX_SLICES = MAX_COLORS
# How many groups a histogram aims for, at most. Round edges can add one or two.
MAX_GROUPS = 20
# A chart reads the whole result. Past this, it would be a list and not a chart.
MAX_ROWS_READ = 100_000

ChartType = Literal["bar", "line", "area", "pie", "scatter", "histogram"]

_NUMBERS = frozenset(
    {
        PlanDataType.INTEGER,
        PlanDataType.NUMBER,
        PlanDataType.DECIMAL,
        PlanDataType.CURRENCY,
        PlanDataType.PERCENTAGE,
    }
)


def _only_what_it_has(sent: dict[str, Any], sometimes: Mapping[str, Any]) -> Any:
    """Leave out what only some charts have, where this one has nothing.

    So bars and lines are sent exactly as before P45, and a line with 500 points
    doesn't say 500 times that it has no "share". The serializers that call this have
    no return type on purpose: with one, the API's schema would lose the fields.
    """

    for key, nothing in sometimes.items():
        if key in sent and sent[key] == nothing:
            del sent[key]
    return sent


class ChartSeries(BaseModel):
    """One color of a chart: a number column, or one value of the splitting column."""

    # The label of a column, or a value from the table.
    name: JsonValue
    # A value has the data type of its column, so the page writes it like the table.
    data_type: PlanDataType | None = None

    model_config = ConfigDict(extra="forbid", frozen=True)


class ChartPoint(BaseModel):
    """One place along the bottom, one group of bars, one slice or one dot.

    In a histogram it is one group: `x` and `at` are where the group starts, and its
    number is how many rows it holds.
    """

    # The label, as the table has it. None is an empty cell.
    x: JsonValue
    # Where a line chart puts it: 0, 1, 2 for months, or the real distance in days.
    at: float
    # One number for each color. None is a gap, never a 0.
    values: tuple[float | None, ...]
    # A slice of a pie: its part of the whole, in percent. The parts add up to 100.
    share: float | None = None
    # A dot of a scatter chart: what its row is called, such as the product.
    name: JsonValue = None

    model_config = ConfigDict(extra="forbid", frozen=True)

    @model_serializer(mode="wrap")
    def _as_sent(self, handler: SerializerFunctionWrapHandler):
        return _only_what_it_has(handler(self), {"share": None, "name": None})


class ResultChart(BaseModel):
    """Everything the page needs to draw the chart. It calculates nothing itself."""

    type: ChartType
    # Made from the column names, such as "Total sales by month".
    title: str
    x_label: str
    x_type: PlanDataType
    # A scatter chart and a histogram have numbers along the bottom, with a unit.
    x_unit: str | None = None
    # All numbers of a chart have one type and one unit.
    value_type: PlanDataType
    value_unit: str | None = None
    # What the numbers are, for the scale of a scatter chart or a histogram: "Units".
    value_label: str | None = None
    series: tuple[ChartSeries, ...] = Field(min_length=1, max_length=MAX_COLORS)
    points: tuple[ChartPoint, ...] = Field(min_length=2, max_length=MAX_LINE_POINTS)
    # What the chart leaves out or does differently, such as "The 20 highest of 45."
    notes: tuple[str, ...] = Field(default=(), max_length=6)
    # Areas in several colors lie on top of each other, so that their top is the sum.
    stacked: bool = False
    # A pie: the whole that its slices are parts of.
    total: float | None = None
    # A pie: how many rows of the table its last slice adds up, as "Other". 0 is none.
    # That slice has a name of ours, which is no value of the x column.
    rest: int = Field(default=0, ge=0)
    # A histogram: how wide each group is. The last group also holds its upper edge,
    # unless the column has whole numbers.
    group_width: float | None = Field(default=None, gt=0)
    # A scatter chart: the column that names a dot, such as "Product".
    name_label: str | None = None
    name_type: PlanDataType | None = None

    model_config = ConfigDict(extra="forbid", frozen=True)

    @model_serializer(mode="wrap")
    def _as_sent(self, handler: SerializerFunctionWrapHandler):
        return _only_what_it_has(handler(self), _NOT_IN_EVERY_CHART)


_NOT_IN_EVERY_CHART: dict[str, Any] = {
    "x_unit": None,
    "value_label": None,
    "stacked": False,
    "total": None,
    "rest": 0,
    "group_width": None,
    "name_label": None,
    "name_type": None,
}


@dataclass(frozen=True, slots=True)
class ChartAnswer:
    chart: ResultChart | None = None
    # Why there is no chart, if the user should hear it.
    reason: str | None = None


# ------------------------------------------------------------------------ the question


_CHART = r"(?:charts?|graphs?|plots?|diagrams?)"
_WANTS_NONE = re.compile(
    rf"\b(?:no|without(?:\s+(?:a|an|any|the))?)\s+{_CHART}\b",
    re.IGNORECASE,
)
_AS_A = r"\bas\s+(?:an?\s+)?"
# "As columns" isn't here: "show the months as columns" asks for another table.
_ASKS_FOR_ONE = re.compile(
    rf"\b(?:{_CHART}|plotted|visuali[sz]\w*|scatterplots?|histograms?"
    r"|heat\s?maps?|tree\s?maps?)\b"
    rf"|{_AS_A}(?:bars|line|area|pie|donut|doughnut)\b",
    re.IGNORECASE,
)
# "Area", "pie", "box" or "cluster" alone can be a column or a product of the sheet, so
# the word "chart" must follow. And "sales by area chart" still names a column.
_NO_COLUMN = r"(?<!\bby\s)(?<!\bper\s)"
# The types that the page can draw, and how a question names each of them.
_ASKS_FOR: dict[ChartType, re.Pattern[str]] = {
    kind: re.compile(pattern, re.IGNORECASE)
    for kind, pattern in {
        "line": rf"\blines?[\s-]?{_CHART}\b|{_AS_A}line\b",
        "bar": rf"\b(?:bar|column)s?[\s-]?{_CHART}\b|{_AS_A}bars\b",
        "area": rf"{_NO_COLUMN}\bareas?[\s-]?{_CHART}\b|{_AS_A}area\b",
        "pie": (
            rf"{_NO_COLUMN}\b(?:pie|donut|doughnut)s?[\s-]?{_CHART}\b"
            rf"|{_AS_A}(?:pie|donut|doughnut)\b"
        ),
        "scatter": rf"{_NO_COLUMN}\bscatter[\s-]?{_CHART}\b|\bscatterplots?\b",
        "histogram": r"\bhistograms?\b",
    }.items()
}
# The types that come later.
_ASKS_FOR_ANOTHER_TYPE = re.compile(
    rf"{_NO_COLUMN}"
    r"\b(?:(bubble|radar|funnel|waterfall|box|cluster)"
    rf"[\s-]?{_CHART}"
    r"|(heat\s?map|tree\s?map)s?"
    r"|(correlation|confusion)\s+matri(?:x|ces))\b",
    re.IGNORECASE,
)


def wants_no_chart(question: str) -> bool:
    """Return whether the question says so: "Compare sales by region, no chart"."""

    return _WANTS_NONE.search(question) is not None


def _asks_for_a_chart(question: str) -> bool:
    return _ASKS_FOR_ONE.search(question) is not None


def _type_in_the_question(question: str) -> ChartType | None:
    """Return the type that the question names, if it names one and only one."""

    named = [kind for kind, asks in _ASKS_FOR.items() if asks.search(question)]
    return named[0] if len(named) == 1 else None


def question_about_the_chart(question: str, earlier: Sequence[str] = ()) -> str:
    """Return the question whose words decide about the chart.

    For a follow-up question, that is the newest question of its thread that says
    something about a chart (P23). After "Show sales by region as a pie chart", the
    follow-up "make it a bar chart" asks for bars and no longer for a pie. And "now
    only North" still wants the line that "Show monthly sales as a line chart" asked
    for. `earlier` has the oldest question first.
    """

    for words in (question, *reversed(earlier)):
        if _ASKS_FOR_ONE.search(words) or _ASKS_FOR_ANOTHER_TYPE.search(words):
            return words
    return question


# ---------------------------------------------------------------------- the chart type


_DRAWN: dict[str, ChartType] = {
    "bar": "bar",
    "bars": "bar",
    "column": "bar",
    "columns": "bar",
    "line": "line",
    "lines": "line",
    "area": "area",
    "areas": "area",
    "pie": "pie",
    "donut": "pie",
    "doughnut": "pie",
    "scatter": "scatter",
    "scatterplot": "scatter",
    "histogram": "histogram",
    "histograms": "histogram",
}
# Types that come later (P45). A word that isn't here is a mistake of the planner.
_NOT_YET = {
    "bubble": "Bubble charts",
    "box": "Box plots",
    "boxplot": "Box plots",
    "heatmap": "Heatmaps",
    "radar": "Radar charts",
    "treemap": "Treemaps",
    "funnel": "Funnel charts",
    "waterfall": "Waterfall charts",
    "cluster": "Cluster charts",
    "clusters": "Cluster charts",
    "correlation": "Correlation matrices",
    "confusion": "Confusion matrices",
}
_NO_TYPE = frozenset({"none", "no", "null", "nothing", "table"})
_COULD_NOT_DRAW = "The chart couldn't be drawn. The table shows the numbers."


def _not_yet(words: Sequence[str]) -> str | None:
    """Return why not, if the words name a type that can't be drawn yet."""

    # "Heat map" and "box plot" are written as one word or as two.
    names = [*words, *(one + other for one, other in pairwise(words))]
    for name in names:
        if name in _NOT_YET:
            return f"{_NOT_YET[name]} aren't available yet. {_AVAILABLE}"
    return None


_AVAILABLE = "Bar, line, area, pie and scatter charts are, and histograms too."
_IN_DIFFERENT_CURRENCIES = (
    "No chart, because a column has amounts in different currencies."
)
# When a type doesn't fit the numbers, the chart that does is drawn. The note says why.
_NEEDS_TIME = {
    "line": "Shown as bars: a line needs dates or numbers along the bottom.",
    "area": "Shown as bars: an area needs dates or numbers along the bottom.",
}
_ONE_NUMBER_PER_SLICE = "Shown as bars: a pie has room for one number per name."
_NO_TOTALS = "Shown as bars: a pie needs totals or counts, which add up to a whole."
_ROWS_LEFT_OUT = (
    "Shown as bars: the table leaves rows out, so its numbers are no whole."
)
_BELOW_ZERO = "Shown as bars: a pie can't show a number below 0."
_TOO_FEW_SLICES = "Shown as bars: a pie needs at least two parts."
_STACKED = "The areas lie on top of each other, so the top edge is their total."
_NOT_STACKED = (
    "Shown as lines: areas lie on top of each other. That needs parts of one total, "
    "with none missing or below 0."
)
_TWO_NUMBER_COLUMNS = "Shown as bars: a scatter chart needs two columns of numbers."
_NOTHING_TO_COUNT = "Shown as bars: a histogram counts one column of numbers."


@dataclass(frozen=True, slots=True)
class _Totals:
    """What the plan says about the numbers of a chart."""

    # They are the totals or the counts of groups, so adding them up makes sense. The
    # average of two regions isn't the sum of their averages.
    add_up: bool = False
    # A later step left rows out, such as "top 5". So the table isn't the whole.
    rows_left_out: bool = False
    # They are the columns of a pivot table: each one is a part of the same total.
    parts: bool = False


@dataclass(frozen=True, slots=True)
class ChartDesign:
    """A choice of the planner that fits the columns of the result."""

    type: ChartType
    # Along the bottom, or what names a slice. A histogram counts this column.
    x: PlanColumn
    # Empty for a histogram: its numbers are how many rows each group holds.
    y: tuple[PlanColumn, ...]
    series: PlanColumn | None
    # "month", if a step of the plan made the column along the bottom with date_trunc.
    made_as: str | None
    # Whether the user hears why a chart is left out.
    asked_for: bool
    notes: tuple[str, ...] = ()
    # Whether the numbers add up to a whole. A pie needs that, and so do areas that
    # lie on top of each other.
    totals: _Totals = _Totals()
    # A scatter chart: the column that says what a dot is, such as the product.
    name: PlanColumn | None = None


def design_chart(
    *,
    choice: PlanChart | None,
    question: str,
    columns: Sequence[PlanColumn],
    steps: Sequence[PlanStep] = (),
    mixed_units: bool = False,
) -> ChartDesign | ChartAnswer:
    """Check the choice against the columns of the result. This reads no rows."""

    if wants_no_chart(question):
        return ChartAnswer()
    # The question says it most clearly. The planner can miss it.
    asked_for_another = _ASKS_FOR_ANOTHER_TYPE.search(question)
    if asked_for_another:
        named = "".join(filter(None, asked_for_another.groups())).lower()
        return ChartAnswer(reason=_not_yet(["".join(named.split())]))
    asked_for = _asks_for_a_chart(question)

    def no_chart(reason: str = _COULD_NOT_DRAW) -> ChartAnswer:
        return ChartAnswer(reason=reason if asked_for else None)

    words = re.findall(r"[a-z]+", choice.type.lower()) if choice else []
    if not words or words[0] in _NO_TYPE:
        return no_chart()
    kind = _type_in_the_question(question)
    if kind is None:
        if reason := _not_yet(words):
            return ChartAnswer(reason=reason)
        kind = next((_DRAWN[word] for word in words if word in _DRAWN), None)
    if kind is None:
        return no_chart()
    # Only columns that a reader finds in the table, so never "c_0001".
    clear = clear_columns(columns)
    x = _find(choice.x, clear)
    y = tuple(_find(name, clear) for name in choice.y)
    series = _find(choice.series, clear) if choice.series else None
    notes = []

    if kind == "histogram":
        counted = _counted(choice, x, y)
        if counted is not None:
            if mixed_units:
                return no_chart(_IN_DIFFERENT_CURRENCIES)
            return ChartDesign(
                type="histogram",
                x=counted,
                y=(),
                series=None,
                made_as=None,
                asked_for=asked_for,
            )
        # The table has a row for each group already, so the groups are compared.
        kind = "bar"
        notes.append(_NOTHING_TO_COUNT)
    if kind == "scatter" and (x is None or x.data_type not in _NUMBERS):
        # Names along the bottom are groups, and bars compare groups.
        kind = "bar"
        notes.append(_TWO_NUMBER_COLUMNS)
    elif kind == "scatter" and len(y) != 1:
        # One number up the side. With two, a row would be two dots.
        return no_chart()

    drawn = [x, *y, *([series] if choice.series else [])]
    if not y or None in drawn or len({column.key for column in drawn}) < len(drawn):
        return no_chart()
    if any(column.data_type not in _NUMBERS for column in y):
        return no_chart()
    if mixed_units:
        # "€200" and "$100" count as 200 and 100, so one bar would be twice the other.
        return no_chart(_IN_DIFFERENT_CURRENCIES)
    if len({_unit(column) for column in y}) > 1:
        # Sales and a margin in % would share one scale.
        names = " and ".join(column_name(column) for column in y[:2])
        return no_chart(f"No chart, because {names} have different units.")
    if len(y) > MAX_COLORS or (series is not None and len(y) > 1):
        return no_chart("No chart, because it would need more than five colors.")

    if kind in _NEEDS_TIME and x.data_type not in _NUMBERS | {
        PlanDataType.DATE,
        PlanDataType.PERIOD,
    }:
        # Names come in alphabetical order, with Friday before Monday.
        notes.append(_NEEDS_TIME[kind])
        kind = "bar"
    if kind == "pie" and (len(y) > 1 or series is not None):
        notes.append(_ONE_NUMBER_PER_SLICE)
        kind = "bar"
    return ChartDesign(
        type=kind,
        x=x,
        y=y,
        series=series,
        made_as=_made_as(steps, x.key),
        asked_for=asked_for,
        notes=tuple(notes),
        totals=_totals(steps, y) if kind in {"pie", "area"} else _Totals(),
        name=_name_of_a_dot(clear, drawn) if kind == "scatter" else None,
    )


def _counted(
    choice: PlanChart,
    x: PlanColumn | None,
    y: Sequence[PlanColumn | None],
) -> PlanColumn | None:
    """Return the number column that a histogram counts, if the choice names one.

    The planner writes it as x and leaves y empty. It can also write it as y, or as
    both. With two different columns, the table has its groups and their numbers
    already, and counting the groups again would be a wrong chart.
    """

    named = [*([x] if choice.x else []), *y]
    if not named or None in named or len({column.key for column in named}) > 1:
        return None
    return named[0] if named[0].data_type in _NUMBERS else None


def _name_of_a_dot(
    clear: Mapping[str, PlanColumn],
    drawn: Sequence[PlanColumn],
) -> PlanColumn | None:
    """Return the column that says what a row is, for the read-out of its dot."""

    used = {column.key for column in drawn}
    names = [
        column
        for column in clear.values()
        if column.key not in used and names_a_row(column)
    ]
    # "Laptop" says more than the day of its sale.
    words = [column for column in names if column.data_type is PlanDataType.STRING]
    return next(iter(words or names), None)


def _find(name: str | None, columns: Mapping[str, PlanColumn]) -> PlanColumn | None:
    """Return the column that the planner means, by its key or by its label."""

    wanted = _plain(name or "")
    found = [
        column
        for column in columns.values()
        if wanted and wanted in {_plain(column.key), _plain(column.label)}
    ]
    return found[0] if len(found) == 1 else None


def _plain(name: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", name).casefold().split())


def _unit(column: PlanColumn) -> tuple[str, str]:
    kind = (
        column.data_type.value
        if column.data_type in {PlanDataType.CURRENCY, PlanDataType.PERCENTAGE}
        else "number"
    )
    return kind, (column.unit or "").strip().casefold()


def _steps_back(steps: Sequence[PlanStep]) -> Iterator[PlanStep]:
    """Yield the steps from the last one back, each before the step that reads it.

    A step that reads two tables, such as a join, is the last one that this yields.
    """

    made_by = {step.output_alias: step for step in steps}
    read = {alias for step in steps for alias in step_input_aliases(step)}
    last = [step for step in steps if step.output_alias not in read]
    step = last[0] if len(last) == 1 else None
    while step is not None:
        yield step
        step = made_by.get(getattr(step, "input_alias", ""))


def _made_as(steps: Sequence[PlanStep], key: str) -> str | None:
    """Return "month" if the plan made this column of the result with date_trunc.

    Then it is certain that a missing month had no rows. A date column of the sheet
    doesn't say that: its dates can be a month apart, or a day.
    """

    for step in _steps_back(steps):
        match step:
            case DeriveColumnStep(output_column=made, expression=made_with) if (
                made.key == key
            ):
                if isinstance(made_with, CastExpression):
                    # A month can also be written as a label, such as "2025-06".
                    made_with = made_with.expression
                if isinstance(made_with, DateTruncExpression):
                    return made_with.granularity
                return None
            case RenameColumnsStep(renames=renames):
                key = _before(renames, key)
            case AggregateStep(group_by=groups) | PivotStep(index_columns=groups):
                if key not in groups:
                    return None
            case FillMissingStep(rules=rules):
                if any(rule.column_key == key for rule in rules):
                    return None
            case (
                DeriveColumnStep()
                | FilterRowsStep()
                | SortRowsStep()
                | TopRowsStep()
                | SelectColumnsStep()
                | DeduplicateStep()
            ):
                pass
            case _:
                return None
    return None


def _before(renames: Iterable[Any], key: str) -> str:
    """Return the key that a column had before a step gave it a new one."""

    return next((item.source_key for item in renames if item.output_key == key), key)


_ADD_UP = frozenset({"sum", "count"})


def _totals(steps: Sequence[PlanStep], y: Sequence[PlanColumn]) -> _Totals:
    """Return whether the plan made these number columns as totals or counts."""

    each = [_totals_of(steps, column.key) for column in y]
    return _Totals(
        add_up=all(made.add_up for made in each),
        rows_left_out=any(made.rows_left_out for made in each),
        parts=all(made.parts for made in each),
    )


def _totals_of(steps: Sequence[PlanStep], key: str) -> _Totals:
    """Follow one number column back to the step that added it up, if one did.

    Only a sum and a count add up. The number of different customers doesn't: one
    customer can buy in two regions.
    """

    rows_left_out = False
    for step in _steps_back(steps):
        match step:
            case AggregateStep(metrics=metrics):
                function = next(
                    (
                        metric.function
                        for metric in metrics
                        if metric.output_column.key == key
                    ),
                    None,
                )
                return _Totals(function in _ADD_UP, rows_left_out)
            case PivotStep(index_columns=groups, aggregation=function):
                return _Totals(
                    key not in groups and function in _ADD_UP,
                    rows_left_out,
                    parts=True,
                )
            case RenameColumnsStep(renames=renames):
                key = _before(renames, key)
            case FilterRowsStep() | TopRowsStep() | DeduplicateStep():
                rows_left_out = True
            case DeriveColumnStep(output_column=made) if made.key == key:
                return _Totals()
            case FillMissingStep(rules=rules) if any(
                # A total that is missing can be written as 0. An average can't.
                rule.column_key == key
                and (rule.strategy != "constant" or rule.value != 0)
                for rule in rules
            ):
                return _Totals()
            case (
                DeriveColumnStep()
                | FillMissingStep()
                | SortRowsStep()
                | SelectColumnsStep()
            ):
                pass
            case _:
                return _Totals()
    return _Totals()


# ------------------------------------------------------------- periods without a gap


@dataclass(frozen=True, slots=True)
class _Periods:
    """Periods that follow each other, such as months. So a missing one can be seen."""

    name: str
    # Which period a value of the table is, counted from some start. None is no period.
    number: Callable[[Any], int | None]
    # And back to a value, for a period that the table doesn't have.
    value: Callable[[int], Any]
    # How the page writes that value.
    data_type: PlanDataType


def _first_day(value: Any, *, months: int) -> date | None:
    """Return the day, if it starts a period of so many months."""

    if not isinstance(value, date):
        return None
    return value if value.day == 1 and (value.month - 1) % months == 0 else None


def _label_number(pattern: str, count: Callable[[re.Match[str]], int]):
    def number(value: Any) -> int | None:
        found = re.fullmatch(pattern, value) if isinstance(value, str) else None
        return count(found) if found else None

    return number


def _as_day(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _day_number(value: Any) -> int | None:
    day = _as_day(value)
    return day.toordinal() if day else None


def _week_number(value: Any) -> int | None:
    day = _as_day(value)
    # date_trunc starts a week on Monday.
    return (day.toordinal() - 1) // 7 if day and day.weekday() == 0 else None


def _month_label(number: int) -> str:
    return f"{number // 12:04d}-{number % 12 + 1:02d}"


def _quarter_label(number: int) -> str:
    return f"{number // 4:04d} Q{number % 4 + 1}"


# The plan made the column with date_trunc. A day stays a day. A month is written as
# its label, so that the page shows "Jun 2025" and not "Jun 1, 2025".
_MADE_AS = {
    "day": _Periods(
        "day",
        _day_number,
        lambda number: date.fromordinal(number),
        PlanDataType.DATE,
    ),
    "week": _Periods(
        "week",
        _week_number,
        lambda number: date.fromordinal(number * 7 + 1),
        PlanDataType.DATE,
    ),
    "month": _Periods(
        "month",
        lambda value: (
            day.year * 12 + day.month - 1
            if (day := _first_day(_as_day(value), months=1))
            else _MONTH_LABEL.number(value)
        ),
        _month_label,
        PlanDataType.PERIOD,
    ),
    "quarter": _Periods(
        "quarter",
        lambda value: (
            day.year * 4 + (day.month - 1) // 3
            if (day := _first_day(_as_day(value), months=3))
            else _QUARTER_LABEL.number(value)
        ),
        _quarter_label,
        PlanDataType.PERIOD,
    ),
    "year": _Periods(
        "year",
        lambda value: (
            day.year
            if (day := _first_day(_as_day(value), months=12))
            else _YEAR_LABEL.number(value)
        ),
        lambda number: f"{number:04d}",
        PlanDataType.PERIOD,
    ),
}
# A period column of the sheet says it with its labels.
_MONTH_LABEL = _Periods(
    "month",
    _label_number(
        r"(\d{4})-(0[1-9]|1[0-2])",
        lambda found: int(found[1]) * 12 + int(found[2]) - 1,
    ),
    _month_label,
    PlanDataType.PERIOD,
)
_QUARTER_LABEL = _Periods(
    "quarter",
    _label_number(
        r"(\d{4}) Q([1-4])",
        lambda found: int(found[1]) * 4 + int(found[2]) - 1,
    ),
    _quarter_label,
    PlanDataType.PERIOD,
)
_YEAR_LABEL = _Periods(
    "year",
    _label_number(r"(\d{4})", lambda found: int(found[1])),
    lambda number: f"{number:04d}",
    PlanDataType.PERIOD,
)
_FISCAL_YEAR_LABEL = _Periods(
    "year",
    _label_number(r"FY(\d{4})", lambda found: int(found[1])),
    lambda number: f"FY{number:04d}",
    PlanDataType.PERIOD,
)
# A month of a sheet without years: "month-02".
_MONTH_OF_THE_YEAR = _Periods(
    "month",
    _label_number(r"month-(0[1-9]|1[0-2])", lambda found: int(found[1])),
    lambda number: f"month-{number:02d}",
    PlanDataType.PERIOD,
)
_LABELS = (
    _MONTH_LABEL,
    _QUARTER_LABEL,
    _YEAR_LABEL,
    _FISCAL_YEAR_LABEL,
    _MONTH_OF_THE_YEAR,
)


def _periods_of(design: ChartDesign, values: Sequence[Any]) -> _Periods | None:
    """Return the periods along the bottom, if every value is one of them."""

    if not values or design.x.data_type not in {
        PlanDataType.DATE,
        PlanDataType.PERIOD,
    }:
        return None
    candidates = (
        (_MADE_AS[design.made_as],)
        if design.made_as
        else _LABELS
        if design.x.data_type is PlanDataType.PERIOD
        else ()
    )
    for periods in candidates:
        numbers = {periods.number(value) for value in values}
        if None not in numbers and len(numbers) == len(values):
            return periods
    return None


# ------------------------------------------------------------------------- the points


@dataclass(slots=True)
class _Place:
    """One place along the bottom, with its numbers for each color."""

    x: Any
    at: float = 0.0
    values: dict[Any, float | None] = field(default_factory=dict)


def draw_chart(
    design: ChartDesign,
    rows: Iterable[Sequence[Any]],
    columns: Sequence[PlanColumn],
    *,
    max_points: int = MAX_LINE_POINTS,
) -> ChartAnswer:
    """Fill the chart from all rows of the result, or say why there is none."""

    index = {column.key: number for number, column in enumerate(columns)}
    if design.type == "histogram":
        return _as_a_histogram(design, rows, index[design.x.key])
    if design.type == "scatter":
        return _as_dots(design, rows, index, max_points)
    x_at, series_at = index[design.x.key], None
    if design.series is not None:
        series_at = index[design.series.key]
    y_at = [index[column.key] for column in design.y]
    x_name = column_name(design.x)

    notes = list(design.notes)
    # The colors: the number columns, or the values of the splitting column.
    colors: list[Any] = [] if design.series else [column.key for column in design.y]
    places: dict[Any, _Place] = {}
    # Rows without a label. A line leaves them out, and bars can show one of them.
    without_x, twice_without_x = 0, False
    for row in rows:
        x = _no_empty_text(row[x_at])
        if series_at is None:
            numbers = {key: _number(row[at]) for key, at in zip(colors, y_at)}
        else:
            color = _no_empty_text(row[series_at])
            if color not in colors:
                colors.append(color)
            numbers = {color: _number(row[y_at[0]])}
        place = places.setdefault(x, _Place(x))
        if place.values.keys() & numbers.keys():
            if x is not None:
                # Two bars would have the same name, and a line would go back.
                return _no_chart(
                    design,
                    f"No chart, because several rows have the same {x_name}.",
                )
            twice_without_x = True
        place.values.update(numbers)
        without_x += x is None
        if len(colors) > MAX_COLORS:
            return _no_chart(
                design,
                "No chart, because it would need more than five colors.",
            )

    if design.type == "pie":
        sizes = [place.values.get(colors[0]) for place in places.values()]
        if reason := _no_pie(design, sizes):
            design, notes = replace(design, type="bar"), [*notes, reason]
    # The slices of a pie are names, also when they are months.
    in_time = design.type != "pie" and design.x.data_type in {
        PlanDataType.DATE,
        PlanDataType.PERIOD,
    }
    periods = None
    if in_time:
        periods = _periods_of(design, [x for x in places if x is not None])
    if in_time and periods is None and design.x.data_type is PlanDataType.PERIOD:
        # Labels that this code can't put in order, such as "Spring 2025".
        in_time = False
    elif design.type in _NEEDS_TIME:
        in_time = True
    if in_time and None in places:
        # A row without a date has no place along the bottom.
        del places[None]
        notes.append(_rows_without(without_x, x_name))
    elif twice_without_x:
        return _no_chart(design, f"No chart, because several rows have no {x_name}.")
    drawn = list(places.values())
    if len(drawn) < 2:
        return _no_chart(design, "No chart, because there is only one value to draw.")
    if all(value is None for place in drawn for value in place.values.values()):
        return _no_chart(design, "No chart, because there are no numbers to draw.")

    if design.type == "pie":
        return _as_a_pie(design, drawn, colors[0], notes)
    if not in_time:
        return _as_bars(design, drawn, colors, notes)
    most = _most(design, colors, max_points)
    if periods is not None:
        drawn, note = _every_period(drawn, periods, most)
        x_type = periods.data_type
    else:
        drawn, note = _by_distance(drawn, most, "" if design.type == "bar" else "points")
        x_type = design.x.data_type
    notes += note
    stacked = design.type == "area" and len(colors) > 1
    if stacked and _lie_on_top(design, drawn, colors):
        notes.insert(0, _STACKED)
    elif stacked:
        # Lines can cross. Areas that do would hide each other.
        design, stacked = replace(design, type="line"), False
        notes.append(_NOT_STACKED)
    return _finished(design, drawn, colors, notes, x_type, stacked=stacked)


def _no_chart(design: ChartDesign, reason: str) -> ChartAnswer:
    """Say why there is no chart, but only to a user who asked for one."""

    return ChartAnswer(reason=reason if design.asked_for else None)


def _rows_without(count: int, what: str) -> str:
    rows = "1 row has" if count == 1 else f"{count:,} rows have"
    they = "it isn't" if count == 1 else "they aren't"
    return f"{rows} no {what}, so {they} in the chart."


def _as_bars(
    design: ChartDesign,
    drawn: list[_Place],
    colors: Sequence[Any],
    notes: list[str],
) -> ChartAnswer:
    """Compare names. If there are too many, keep the highest ones."""

    if design.type in _NEEDS_TIME:
        notes = [*notes, _NEEDS_TIME[design.type]]
        design = replace(design, type="bar")
    most = _most(design, colors, MAX_LINE_POINTS)
    if len(drawn) > most:
        if design.series is None:
            sizes = [place.values.get(colors[0]) for place in drawn]
        else:
            sizes = [_total(place.values.values()) for place in drawn]
        known = [size for size in sizes if size is not None]
        # A table that starts with the lowest one is about the lowest ones.
        lowest = (
            len(known) > 1
            and known[0] < known[-1]
            and all(one <= other for one, other in pairwise(known))
        )
        ranked = sorted(
            (pair for pair in zip(sizes, drawn) if pair[0] is not None),
            key=lambda pair: pair[0],
            reverse=not lowest,
        )
        by = ""
        if design.series is None and len(colors) > 1:
            by = f", by {column_name(design.y[0])}"
        notes = [
            *notes,
            f"The {most} {'lowest' if lowest else 'highest'} of {len(drawn):,}{by}.",
        ]
        drawn = [place for _, place in ranked[:most]]
    for number, place in enumerate(drawn):
        place.at = float(number)
    return _finished(design, drawn, colors, notes, design.x.data_type)


def _most(design: ChartDesign, colors: Sequence[Any], max_points: int) -> int:
    """Return how many places along the bottom fit in the chart."""

    if design.type in _NEEDS_TIME:
        return min(max_points, MAX_LINE_POINTS)
    return max(2, min(MAX_BAR_GROUPS, MAX_BARS // max(1, len(colors))))


def _every_period(
    drawn: list[_Place],
    periods: _Periods,
    most: int,
) -> tuple[list[_Place], list[str]]:
    """Put the periods in order, with a gap for each one that the table doesn't have.

    A month without orders isn't in the table at all. Without its gap, a line would
    go straight from May to July, as if June were in between them.
    """

    by_number = {periods.number(place.x): place for place in drawn}
    first, last = min(by_number), max(by_number)
    # From the last one back, so that a long time doesn't take long.
    numbers = range(last, max(first, last - most + 1) - 1, -1)
    places = []
    for number in reversed(numbers):
        place = by_number.get(number) or _Place(None)
        place.x, place.at = periods.value(number), float(number - numbers[-1])
        places.append(place)
    count = last - first + 1
    if count <= most:
        return places, []
    return places, [f"The last {most:,} of {count:,} {periods.name}s."]


def _by_distance(
    drawn: list[_Place],
    most: int,
    what: str,
) -> tuple[list[_Place], list[str]]:
    """Put dates or numbers in order, as far apart as they really are."""

    def position(value: Any) -> float:
        return float(value.toordinal() if isinstance(value, date) else value)

    places = sorted(drawn, key=lambda place: position(place.x))
    note = []
    if len(places) > most:
        note = [f"The last {most:,} of {len(places):,} {what}".rstrip() + "."]
        places = places[-most:]
    start = position(places[0].x) if isinstance(places[0].x, date) else 0.0
    for place in places:
        place.at = position(place.x) - start
    return places, note


def _lie_on_top(
    design: ChartDesign,
    drawn: Sequence[_Place],
    colors: Sequence[Any],
) -> bool:
    """Return whether areas in several colors can lie on top of each other.

    Their top edge is then the sum of them all. So they must be parts of one total,
    such as the sales of each region. Sales and costs are not: nobody wants their sum.

    A part that the table doesn't have is 0 then: the total or the count of no rows.
    That isn't certain after a step left rows out, so then a gap stops the areas.
    """

    made = design.totals
    if not made.add_up or not (made.parts or design.series is not None):
        return False
    values = [place.values.get(color) for place in drawn for color in colors]
    if any(value is not None and value < 0 for value in values):
        return False
    if None in values:
        if made.rows_left_out:
            return False
        for place in drawn:
            for color in colors:
                if place.values.get(color) is None:
                    place.values[color] = 0.0
    return True


def _finished(
    design: ChartDesign,
    drawn: list[_Place],
    colors: Sequence[Any],
    notes: list[str],
    x_type: PlanDataType,
    *,
    stacked: bool = False,
) -> ChartAnswer:
    types = {column.data_type for column in design.y}
    unit = design.y[0].unit
    if design.series is None:
        series = [
            ChartSeries(name=clean_label(column.label)) for column in design.y
        ]
    else:
        series = [
            ChartSeries(name=shown_value(color), data_type=design.series.data_type)
            for color in colors
        ]
    return ChartAnswer(
        chart=ResultChart(
            type=design.type,
            title=_title(design),
            x_label=clean_label(design.x.label),
            x_type=x_type,
            value_type=types.pop() if len(types) == 1 else PlanDataType.DECIMAL,
            value_unit=unit,
            series=tuple(series),
            points=tuple(
                ChartPoint(
                    x=shown_value(place.x),
                    at=place.at,
                    values=tuple(place.values.get(color) for color in colors),
                )
                for place in drawn
            ),
            notes=tuple(notes),
            stacked=stacked,
        )
    )


# ---------------------------------------------------------------------------- a pie


def _no_pie(design: ChartDesign, sizes: Sequence[float | None]) -> str | None:
    """Return why these numbers make no pie, or None if they do.

    A pie says: this is the whole, and these are its parts. So the numbers must add
    up to something. The totals or the counts of all groups do, and so do percentages
    that make 100. Averages don't, and neither do the five highest totals.
    """

    known = [size or 0.0 for size in sizes]
    made = design.totals
    if not made.add_up:
        percentages = design.y[0].data_type is PlanDataType.PERCENTAGE
        if not percentages or abs(math.fsum(known) - 100) > 0.5:
            return _NO_TOTALS
    elif made.rows_left_out:
        return _ROWS_LEFT_OUT
    if min(known, default=0.0) < 0:
        return _BELOW_ZERO
    if sum(size > 0 for size in known) < 2:
        return _TOO_FEW_SLICES
    return None


def _as_a_pie(
    design: ChartDesign,
    drawn: Sequence[_Place],
    color: Any,
    notes: list[str],
) -> ChartAnswer:
    """Show each name as its part of the whole, the largest first."""

    slices = sorted(
        ((shown_value(place.x), place.values.get(color) or 0.0) for place in drawn),
        key=itemgetter(1),
        reverse=True,
    )
    rest = len(slices) - (MAX_SLICES - 1) if len(slices) > MAX_SLICES else 0
    if rest:
        kept = slices[: MAX_SLICES - 1]
        # The sheet can have a name "Other" of its own.
        taken = any(_plain(str(name)) == "other" for name, _ in kept)
        other = "The rest" if taken else "Other"
        notes = [
            *notes,
            f"The {len(kept)} highest of {len(slices):,}. "
            f'The other {rest:,} are added up as "{other}".',
        ]
        slices = [*kept, (other, math.fsum(size for _, size in slices[len(kept) :]))]
    sizes = [size for _, size in slices]
    whole = math.fsum(sizes)
    number = design.y[0]
    return ChartAnswer(
        chart=ResultChart(
            type="pie",
            title=_title(design),
            x_label=clean_label(design.x.label),
            x_type=design.x.data_type,
            value_type=number.data_type,
            value_unit=number.unit,
            series=(ChartSeries(name=clean_label(number.label)),),
            points=tuple(
                ChartPoint(x=name, at=float(at), values=(size,), share=share)
                for at, ((name, size), share) in enumerate(
                    zip(slices, _shares(sizes, whole))
                )
            ),
            notes=tuple(notes),
            total=whole,
            rest=rest,
        )
    )


def _shares(sizes: Sequence[float], whole: float) -> list[float]:
    """Return each part in percent with one decimal, so that they add up to 100.

    Rounding each part on its own can give 33.3 + 33.3 + 33.3 = 99.9.
    """

    exact = [size / whole * 1000 for size in sizes]
    tenths = [math.floor(part) for part in exact]
    # The parts that lose most by rounding down get a tenth of a percent back.
    by_loss = sorted(
        range(len(sizes)),
        key=lambda number: exact[number] - tenths[number],
        reverse=True,
    )
    for number in by_loss[: max(0, 1000 - sum(tenths))]:
        tenths[number] += 1
    return [part / 10 for part in tenths]


# ---------------------------------------------------------------------- a scatter chart


def _as_dots(
    design: ChartDesign,
    rows: Iterable[Sequence[Any]],
    index: Mapping[str, int],
    max_points: int,
) -> ChartAnswer:
    """Draw a dot for each row: one number along the bottom, the other up the side."""

    number = design.y[0]
    x_at, y_at = index[design.x.key], index[number.key]
    color_at = index[design.series.key] if design.series else None
    name_at = index[design.name.key] if design.name else None
    notes = list(design.notes)
    # Each dot: where it is, its color and its name.
    dots: list[tuple[float, float, Any, Any]] = []
    colors: dict[Any, None] = {}
    without = 0
    for row in rows:
        across, up = _number(row[x_at]), _number(row[y_at])
        if across is None or up is None:
            without += 1
            continue
        color = None
        if color_at is not None:
            color = _no_empty_text(row[color_at])
            colors.setdefault(color)
        dots.append((across, up, color, None if name_at is None else row[name_at]))
    if len(dots) < 2:
        return _no_chart(
            design,
            "No chart, because fewer than two rows have both numbers.",
        )
    if without:
        both = f"{column_name(design.x)} or no {column_name(number)}"
        notes.append(_rows_without(without, both))
    if len(colors) > MAX_SCATTER_COLORS:
        notes.append(
            f"Not colored by {column_name(design.series)}, "
            "because it has more than three values."
        )
        design, colors = replace(design, series=None), {}

    # From left to right, so that the arrow keys go through them in order.
    dots.sort(key=itemgetter(0, 1))
    most = max(4, min(max_points, MAX_LINE_POINTS))
    if len(dots) > most:
        count = len(dots)
        dots = _spread(dots, most)
        notes.append(
            f"{len(dots):,} of {count:,} rows, picked evenly. "
            "The lowest and the highest are among them."
        )
    series = [ChartSeries(name=clean_label(number.label))]
    shown: list[Any] = []
    if design.series is not None:
        left = {color for _, _, color, _ in dots}
        shown = [color for color in colors if color in left]
        series = [
            ChartSeries(name=shown_value(color), data_type=design.series.data_type)
            for color in shown
        ]
    return ChartAnswer(
        chart=ResultChart(
            type="scatter",
            title=_title(design),
            x_label=clean_label(design.x.label),
            x_type=design.x.data_type,
            x_unit=design.x.unit,
            value_type=number.data_type,
            value_unit=number.unit,
            value_label=clean_label(number.label),
            series=tuple(series),
            points=tuple(
                ChartPoint(
                    x=across,
                    at=across,
                    values=(
                        tuple(up if color == own else None for own in shown)
                        if shown
                        else (up,)
                    ),
                    name=shown_value(name),
                )
                for across, up, color, name in dots
            ),
            notes=tuple(notes),
            name_label=clean_label(design.name.label) if design.name else None,
            name_type=design.name.data_type if design.name else None,
        )
    )


def _spread(dots: list[Any], most: int) -> list[Any]:
    """Return so many of the dots, picked evenly from left to right.

    The dots are in order along the bottom, so the first and the last one stay. The
    lowest and the highest one stay as well. So the chart still reaches as far as the
    numbers do, and where the rows are dense, the dots are too.
    """

    last = len(dots) - 1
    heights = [up for _, up, _, _ in dots]
    keep = {heights.index(min(heights)), heights.index(max(heights))}
    evenly = most - len(keep)
    keep.update(round(number * last / (evenly - 1)) for number in range(evenly))
    return [dots[number] for number in sorted(keep)]


# ------------------------------------------------------------------------- a histogram


# How wide a group can be, times 10, 100 and so on. So the edges are round numbers.
_ROUND_WIDTHS = (1.0, 2.0, 2.5, 5.0, 10.0)
# 0.3 / 0.1 is 2.9999999999999996, and 0.3 still belongs to the group from 0.3.
_ON_AN_EDGE = 1e-9


def _as_a_histogram(
    design: ChartDesign,
    rows: Iterable[Sequence[Any]],
    at: int,
) -> ChartAnswer:
    """Count how many rows have a number in each group, such as 100 to under 200."""

    name = column_name(design.x)
    notes = list(design.notes)
    numbers, without = [], 0
    for row in rows:
        number = _number(row[at])
        if number is None:
            without += 1
        else:
            numbers.append(number)
    if len(numbers) < 2:
        return _no_chart(design, "No chart, because there is only one value to draw.")
    lowest, highest = min(numbers), max(numbers)
    if lowest == highest:
        return _no_chart(design, f"No chart, because every row has the same {name}.")
    if without:
        notes.append(_rows_without(without, name))

    whole = design.x.data_type is PlanDataType.INTEGER and all(
        number.is_integer() for number in numbers
    )
    start, width, count = _groups(lowest, highest, len(numbers), whole)
    sizes = [0] * count
    for number in numbers:
        group = math.floor((number - start) / width + _ON_AN_EDGE)
        # The highest number can lie on the last edge. It belongs to the last group.
        sizes[min(count - 1, max(0, group))] += 1
    # 0.1 + 0.2 is 0.30000000000000004.
    digits = max(0, 1 - math.floor(math.log10(width)))
    edges = [round(start + group * width, digits) for group in range(count)]
    return ChartAnswer(
        chart=ResultChart(
            type="histogram",
            title=_title(design),
            x_label=clean_label(design.x.label),
            x_type=design.x.data_type,
            x_unit=design.x.unit,
            value_type=PlanDataType.INTEGER,
            value_label="Rows",
            series=(ChartSeries(name="Rows"),),
            points=tuple(
                ChartPoint(x=edge, at=edge, values=(float(size),))
                for edge, size in zip(edges, sizes)
            ),
            notes=tuple(notes),
            group_width=width,
        )
    )


def _groups(
    lowest: float,
    highest: float,
    count: int,
    whole: bool,
) -> tuple[float, float, int]:
    """Return where the first group starts, how wide each is and how many there are.

    Few numbers get few groups, and many get more: from 5 to about 20. The edges are
    round numbers, such as 0, 50 and 100, so that a reader can name a group.
    """

    if whole and highest - lowest < MAX_GROUPS:
        # One group for each whole number, such as a rating from 1 to 5.
        return lowest, 1.0, int(highest - lowest) + 1
    wanted = min(MAX_GROUPS, max(5, math.ceil(math.log2(count)) + 1))
    least = (highest - lowest) / wanted
    power = 10.0 ** math.floor(math.log10(least))
    width = next(
        round_width * power
        for round_width in _ROUND_WIDTHS
        # Whole numbers have no group from 2.5 to 5.
        if round_width * power >= least and not (whole and (round_width * power) % 1)
    )
    start = math.floor(lowest / width + _ON_AN_EDGE) * width
    groups = math.floor((highest - start) / width + _ON_AN_EDGE) + 1
    on_an_edge = abs((highest - start) / width - (groups - 1)) < _ON_AN_EDGE
    if on_an_edge and not whole and groups > 1:
        # No group of its own for the highest number: the last one holds it.
        groups -= 1
    return start, width, groups


# ------------------------------------------------------------------------- the texts


def _title(design: ChartDesign) -> str:
    """Return "Total sales by month", from the names of the columns.

    The planner writes no title: nothing checks its texts (P44).
    """

    if design.type == "histogram":
        return f"Number of rows by {_named(design.x)}"
    title = _named(*design.y)
    if design.type == "scatter":
        title = f"{title} against {_named(design.x)}"
        if design.series is not None:
            title = f"{title}, by {column_name(design.series)}"
    else:
        title = f"{title} by {column_name(design.x)}"
        if design.series is not None:
            title = f"{title} and {column_name(design.series)}"
    return title[0].upper() + title[1:]


def _named(*columns: PlanColumn) -> str:
    """Return "sales and costs (USD)": the names of number columns with their unit."""

    names = [column_name(column) for column in columns]
    named = " and ".join(filter(None, (", ".join(names[:-1]), names[-1])))
    unit = columns[0].unit
    if unit and columns[0].data_type is not PlanDataType.PERCENTAGE:
        if not re.search(rf"(?<!\w){re.escape(unit)}(?!\w)", named, re.IGNORECASE):
            named = f"{named} ({unit})"
    return named


def _no_empty_text(value: Any) -> Any:
    """Return None for an empty cell, also if it holds spaces."""

    return None if isinstance(value, str) and not value.strip() else value


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _total(values: Iterable[float | None]) -> float | None:
    known = [value for value in values if value is not None]
    return sum(known) if known else None


__all__ = [
    "MAX_LINE_POINTS",
    "MAX_ROWS_READ",
    "ChartAnswer",
    "ChartDesign",
    "ChartPoint",
    "ChartSeries",
    "ChartType",
    "ResultChart",
    "design_chart",
    "draw_chart",
    "question_about_the_chart",
    "wants_no_chart",
]
