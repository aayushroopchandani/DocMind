"""Check the chart that the planner chose, and fill it from the finished result.

The planner only says "a line, the month along the bottom, the total sales". Normal code
decides whether that makes a chart at all, and takes every number from the full result.
The page can't do that: it only gets the first 20 rows. This is P22 in
docs/known-problems.md.

A wrong chart is worse than none. So a chart is left out rather than guessed, and when
not everything fits, a note says what is shown.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from itertools import pairwise
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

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
from .table_facts import clean_label, clear_columns


MAX_LINE_POINTS = 500
MAX_BAR_GROUPS = 20
# Two numbers per group make two bars. More than this is too long to read.
MAX_BARS = 40
MAX_COLORS = 5
# A chart reads the whole result. Past this, it would be a list and not a chart.
MAX_ROWS_READ = 100_000

_NUMBERS = frozenset(
    {
        PlanDataType.INTEGER,
        PlanDataType.NUMBER,
        PlanDataType.DECIMAL,
        PlanDataType.CURRENCY,
        PlanDataType.PERCENTAGE,
    }
)


class ChartSeries(BaseModel):
    """One color of a chart: a number column, or one value of the splitting column."""

    # The label of a column, or a value from the table.
    name: JsonValue
    # A value has the data type of its column, so the page writes it like the table.
    data_type: PlanDataType | None = None

    model_config = ConfigDict(extra="forbid", frozen=True)


class ChartPoint(BaseModel):
    """One place along the bottom of a line chart, or one group of bars."""

    # The label, as the table has it. None is an empty cell.
    x: JsonValue
    # Where a line chart puts it: 0, 1, 2 for months, or the real distance in days.
    at: float
    # One number for each color. None is a gap, never a 0.
    values: tuple[float | None, ...]

    model_config = ConfigDict(extra="forbid", frozen=True)


class ResultChart(BaseModel):
    """Everything the page needs to draw the chart. It calculates nothing itself."""

    type: Literal["bar", "line"]
    # Made from the column names, such as "Total sales by month".
    title: str
    x_label: str
    x_type: PlanDataType
    # All numbers of a chart have one type and one unit.
    value_type: PlanDataType
    value_unit: str | None = None
    series: tuple[ChartSeries, ...] = Field(min_length=1, max_length=MAX_COLORS)
    points: tuple[ChartPoint, ...] = Field(min_length=2, max_length=MAX_LINE_POINTS)
    # What the chart leaves out or does differently, such as "The 20 highest of 45."
    notes: tuple[str, ...] = Field(default=(), max_length=6)

    model_config = ConfigDict(extra="forbid", frozen=True)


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
# "As columns" isn't here: "show the months as columns" asks for another table.
_ASKS_FOR_ONE = re.compile(
    rf"\b(?:{_CHART}|plotted|visuali[sz]\w*|histograms?|heat\s?maps?|tree\s?maps?)\b"
    r"|\bas\s+(?:an?\s+)?(?:bars|line|pie|donut|doughnut)\b",
    re.IGNORECASE,
)
_ASKS_FOR_A_LINE = re.compile(
    rf"\blines?[\s-]?{_CHART}\b|\bas\s+(?:an?\s+)?line\b",
    re.IGNORECASE,
)
_ASKS_FOR_BARS = re.compile(
    rf"\b(?:bar|column)s?[\s-]?{_CHART}\b|\bas\s+(?:an?\s+)?bars\b",
    re.IGNORECASE,
)
# "Area", "box" or "cluster" alone can be a column of the sheet, so the word "chart"
# must follow.
_ASKS_FOR_ANOTHER_TYPE = re.compile(
    r"(?<!\bby\s)(?<!\bper\s)"
    r"\b(?:(pie|donut|doughnut|area|scatter|bubble|radar|funnel|waterfall|box|cluster)"
    rf"[\s-]?{_CHART}"
    r"|(histogram|heat\s?map|tree\s?map)s?"
    r"|(correlation|confusion)\s+matri(?:x|ces)"
    r"|as\s+(?:an?\s+)?(pie|donut|doughnut))\b",
    re.IGNORECASE,
)


def wants_no_chart(question: str) -> bool:
    """Return whether the question says so: "Compare sales by region, no chart"."""

    return _WANTS_NONE.search(question) is not None


def _asks_for_a_chart(question: str) -> bool:
    return _ASKS_FOR_ONE.search(question) is not None


def _type_in_the_question(question: str) -> str | None:
    """Return "line" or "bar" if the question names one of them, and only one."""

    line = _ASKS_FOR_A_LINE.search(question) is not None
    bars = _ASKS_FOR_BARS.search(question) is not None
    return None if line == bars else "line" if line else "bar"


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


_DRAWN = {
    "bar": "bar",
    "bars": "bar",
    "column": "bar",
    "columns": "bar",
    "line": "line",
    "lines": "line",
}
# Types that come later (P45). A word that isn't here is a mistake of the planner.
_NOT_YET = {
    "pie": "Pie charts",
    "donut": "Donut charts",
    "doughnut": "Donut charts",
    "area": "Area charts",
    "scatter": "Scatter charts",
    "bubble": "Bubble charts",
    "histogram": "Histograms",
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
            return f"{_NOT_YET[name]} aren't available yet. Bar and line charts are."
    return None


_SHOWN_AS_BARS = "Shown as bars: a line needs dates or numbers along the bottom."


@dataclass(frozen=True, slots=True)
class ChartDesign:
    """A choice of the planner that fits the columns of the result."""

    type: Literal["bar", "line"]
    x: PlanColumn
    y: tuple[PlanColumn, ...]
    series: PlanColumn | None
    # "month", if a step of the plan made the column along the bottom with date_trunc.
    made_as: str | None
    # Whether the user hears why a chart is left out.
    asked_for: bool
    notes: tuple[str, ...] = ()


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
    if reason := _not_yet(words):
        return ChartAnswer(reason=reason)
    kind = _type_in_the_question(question) or next(
        (_DRAWN[word] for word in words if word in _DRAWN),
        None,
    )
    if kind is None:
        return no_chart()
    # Only columns that a reader finds in the table, so never "c_0001".
    clear = clear_columns(columns)
    x = _find(choice.x, clear)
    y = tuple(_find(name, clear) for name in choice.y)
    series = _find(choice.series, clear) if choice.series else None
    drawn = [x, *y, *([series] if choice.series else [])]
    if not y or None in drawn or len({column.key for column in drawn}) < len(drawn):
        return no_chart()
    if any(column.data_type not in _NUMBERS for column in y):
        return no_chart()
    if mixed_units:
        # "€200" and "$100" count as 200 and 100, so one bar would be twice the other.
        return no_chart("No chart, because a column has amounts in different currencies.")
    if len({_unit(column) for column in y}) > 1:
        # Sales and a margin in % would share one scale.
        names = " and ".join(column_name(column) for column in y[:2])
        return no_chart(f"No chart, because {names} have different units.")
    if len(y) > MAX_COLORS or (series is not None and len(y) > 1):
        return no_chart("No chart, because it would need more than five colors.")

    notes = []
    if kind == "line" and x.data_type not in _NUMBERS | {
        PlanDataType.DATE,
        PlanDataType.PERIOD,
    }:
        # Names come in alphabetical order, with Friday before Monday.
        kind = "bar"
        notes.append(_SHOWN_AS_BARS)
    return ChartDesign(
        type=kind,
        x=x,
        y=y,
        series=series,
        made_as=_made_as(steps, x.key),
        asked_for=asked_for,
        notes=tuple(notes),
    )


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


def _made_as(steps: Sequence[PlanStep], key: str) -> str | None:
    """Return "month" if the plan made this column of the result with date_trunc.

    Then it is certain that a missing month had no rows. A date column of the sheet
    doesn't say that: its dates can be a month apart, or a day.
    """

    made_by = {step.output_alias: step for step in steps}
    read = {alias for step in steps for alias in step_input_aliases(step)}
    last = [step for step in steps if step.output_alias not in read]
    step = last[0] if len(last) == 1 else None
    while step is not None:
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
                key = next(
                    (item.source_key for item in renames if item.output_key == key),
                    key,
                )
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
        step = made_by.get(step.input_alias)
    return None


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

    def no_chart(reason: str) -> ChartAnswer:
        return ChartAnswer(reason=reason if design.asked_for else None)

    index = {column.key: number for number, column in enumerate(columns)}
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
                return no_chart(
                    f"No chart, because several rows have the same {x_name}."
                )
            twice_without_x = True
        place.values.update(numbers)
        without_x += x is None
        if len(colors) > MAX_COLORS:
            return no_chart("No chart, because it would need more than five colors.")

    in_time = design.x.data_type in {PlanDataType.DATE, PlanDataType.PERIOD}
    periods = _periods_of(design, [x for x in places if x is not None])
    if in_time and periods is None and design.x.data_type is PlanDataType.PERIOD:
        # Labels that this code can't put in order, such as "Spring 2025".
        in_time = False
    elif design.type == "line":
        in_time = True
    if in_time and None in places:
        # A row without a date has no place along the bottom.
        del places[None]
        rows_word = "1 row has" if without_x == 1 else f"{without_x:,} rows have"
        it = "it isn't" if without_x == 1 else "they aren't"
        notes.append(f"{rows_word} no {x_name}, so {it} in the chart.")
    elif twice_without_x:
        return no_chart(f"No chart, because several rows have no {x_name}.")
    drawn = list(places.values())
    if len(drawn) < 2:
        return no_chart("No chart, because there is only one value to draw.")
    if all(value is None for place in drawn for value in place.values.values()):
        return no_chart("No chart, because there are no numbers to draw.")

    if not in_time:
        return _as_bars(design, drawn, colors, notes)
    most = _most(design, colors, max_points)
    if periods is not None:
        drawn, note = _every_period(drawn, periods, most)
        return _finished(design, drawn, colors, notes + note, periods.data_type)
    drawn, note = _by_distance(drawn, most, "points" if design.type == "line" else "")
    return _finished(design, drawn, colors, notes + note, design.x.data_type)


def _as_bars(
    design: ChartDesign,
    drawn: list[_Place],
    colors: Sequence[Any],
    notes: list[str],
) -> ChartAnswer:
    """Compare names. If there are too many, keep the highest ones."""

    if design.type == "line":
        notes = [*notes, _SHOWN_AS_BARS]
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

    if design.type == "line":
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


def _finished(
    design: ChartDesign,
    drawn: list[_Place],
    colors: Sequence[Any],
    notes: list[str],
    x_type: PlanDataType,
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
        )
    )


def _title(design: ChartDesign) -> str:
    """Return "Total sales by month", from the names of the columns.

    The planner writes no title: nothing checks its texts (P44).
    """

    names = [column_name(column) for column in design.y]
    numbers = " and ".join(filter(None, (", ".join(names[:-1]), names[-1])))
    unit = design.y[0].unit
    if unit and design.y[0].data_type is not PlanDataType.PERCENTAGE:
        if not re.search(rf"(?<!\w){re.escape(unit)}(?!\w)", numbers, re.IGNORECASE):
            numbers = f"{numbers} ({unit})"
    title = f"{numbers} by {column_name(design.x)}"
    if design.series is not None:
        title = f"{title} and {column_name(design.series)}"
    return title[0].upper() + title[1:]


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
    "ResultChart",
    "design_chart",
    "draw_chart",
    "question_about_the_chart",
    "wants_no_chart",
]
