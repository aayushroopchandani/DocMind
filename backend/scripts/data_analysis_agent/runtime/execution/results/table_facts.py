"""Find out what a finished table is about, for the sentence above it (sentences.py).

The table has the numbers, but it doesn't say what they mean: which column names a row,
which number the question is about, and whether rows are missing. The steps that made
the table do, so this reads them from the last one back to the first.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import polars as pl

from ...models.expressions import DateTruncExpression
from ...models.plans import (
    AggregateStep,
    DeduplicateStep,
    DeriveColumnStep,
    FillMissingStep,
    FilterRowsStep,
    JoinStep,
    PivotStep,
    PlanColumn,
    PlanDataType,
    PlanStep,
    RenameColumnsStep,
    SelectColumnsStep,
    SortRowsStep,
    TopRowsStep,
    join_output_schema,
)
from ..contracts import NativeInputTable, NativeRecipe, StepMetrics


TEMPORAL_TYPES = frozenset({PlanDataType.DATE, PlanDataType.PERIOD})
MAX_LABEL_LENGTH = 80

# A number that only names something, such as "Order no." or "Zip code".
_NAMES_A_ROW = re.compile(
    r"(?<!per )\b(id|no|nr|number|code|zip|phone|order|invoice|account|room|floor"
    r"|year|month|week|weekday|day)\W*$",
    re.IGNORECASE,
)
_FREE_TEXT = re.compile(r"\b(comments?|notes?|remarks?|descriptions?)\b", re.IGNORECASE)
_INTERNAL_KEY = re.compile(r"c_\d+", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class TableFacts:
    # What the question is about: one column, or up to three totals.
    numbers: tuple[PlanColumn, ...]
    # The columns that say what a row stands for, such as its region.
    names: tuple[PlanColumn, ...]
    # Columns in which 1 June stands for all of June: {"c_0002": "month"}.
    spans: Mapping[str | None, str]
    # The step that sorted by the number, if there is one.
    ranking: RowStep | None
    # Rows are missing, so the highest one here may not be the highest one of all.
    is_cut: bool
    # How many rows the filters of a list had to choose from.
    filtered_from: int | None


@dataclass(frozen=True, slots=True)
class RowStep:
    """A step that puts the rows in order or leaves some out."""

    step: PlanStep
    count: StepMetrics
    left_rows_out: bool
    # The column of the result that it sorts by first.
    sorted_by: str | None = None

    @property
    def is_highest_first(self) -> bool:
        """Return whether the question is about the highest numbers, not the lowest."""

        if isinstance(self.step, TopRowsStep):
            descending = self.step.order_by[0].direction == "descending"
            return descending == (self.step.take == "first")
        return self.step.keys[0].direction == "descending"


def find_facts(
    *,
    frame: pl.DataFrame,
    columns: tuple[PlanColumn, ...],
    recipe: NativeRecipe,
    step_metrics: tuple[StepMetrics, ...],
) -> TableFacts:
    history = _read_history(recipe, step_metrics, columns)
    clear = clear_columns(columns)
    numbers = [key for key in clear if frame.schema[key].is_numeric()]
    filtered_from = None

    match history.source:
        case AggregateStep(group_by=group_by) | PivotStep(index_columns=group_by):
            totals = [
                key for key in numbers if history.origins[key].keys.difference(group_by)
            ]
            calculated = [key for key in history.calculated if key in totals]
            if isinstance(history.source, PivotStep):
                # Its other columns are named after a value, such as "Laptop".
                totals = calculated
            ranking = history.ranking(totals, totals)
            # To find the profit, a plan adds up the sales and the costs first.
            about = calculated[:1] or totals[:3]
            names = _group_names(frame, clear, map(history.column_for, group_by))
        case source:
            filtered_from = history.filtered_from()
            amounts = [key for key in numbers if not names_a_row(clear[key])]
            dates = [key for key in clear if clear[key].data_type in TEMPORAL_TYPES]
            ranking = history.ranking(
                [*amounts, *dates],
                # An order by date only makes a list easier to read. And with a filter,
                # the question is which rows match.
                amounts if filtered_from is None else (),
            )
            about, names = (), ()
            if ranking is not None and source is not None:
                names = _sheet_names(history, source, clear, ranking.sorted_by)

    if ranking is not None:
        about = (ranking.sorted_by,)
    return TableFacts(
        numbers=tuple(clear[key] for key in about),
        names=names,
        spans={
            history.column_for(step.output_column.key): step.expression.granularity
            for step in recipe.steps
            if isinstance(step, DeriveColumnStep)
            and isinstance(step.expression, DateTruncExpression)
            and step.expression.granularity != "day"
        },
        ranking=ranking,
        is_cut=history.is_cut(ranking),
        filtered_from=filtered_from,
    )


def clean_label(label: str) -> str:
    return " ".join(label.split()).rstrip(": ")


def clear_columns(columns: Sequence[PlanColumn]) -> dict[str, PlanColumn]:
    """Return the columns that a reader can find in the table by their label."""

    labels = Counter(clean_label(column.label).casefold() for column in columns)
    return {
        column.key: column
        for column in columns
        if 0 < len(label := clean_label(column.label)) <= MAX_LABEL_LENGTH
        and labels[label.casefold()] == 1
        and not _INTERNAL_KEY.fullmatch(label)
    }


# ------------------------------------------------------------------------- the steps


@dataclass(frozen=True, slots=True)
class _Origin:
    """The columns of an earlier table that a column of the result is made of."""

    keys: frozenset[str]
    unchanged: bool = True


@dataclass(slots=True)
class _History:
    origins: dict[str, _Origin]
    # The groups or the sheet that the rows come from. None is something else.
    source: AggregateStep | PivotStep | NativeInputTable | None = None
    # Both start with the last step.
    row_steps: list[RowStep] = field(default_factory=list)
    calculated: list[str] = field(default_factory=list)

    def column_for(self, key: str) -> str | None:
        """Return the column of the result that still holds this earlier column."""

        same = _Origin(frozenset({key}))
        return next((name for name, item in self.origins.items() if item == same), None)

    def go_back(
        self,
        made_of: Mapping[str, Iterable[str]],
        *,
        changed: bool = False,
    ) -> None:
        """Say which earlier columns the new columns of a step are made of."""

        for name, origin in self.origins.items():
            if new := origin.keys & made_of.keys():
                self.origins[name] = _Origin(
                    (origin.keys - new).union(*(made_of[key] for key in new)),
                    origin.unchanged and not changed,
                )

    def ranking(
        self,
        rankable: Collection[str],
        sortable: Collection[str],
    ) -> RowStep | None:
        """Return the last "top 3", or else the last sort, by one of these columns."""

        for kind, usable in ((TopRowsStep, rankable), (SortRowsStep, sortable)):
            for item in self.row_steps:
                if isinstance(item.step, kind) and item.sorted_by in usable:
                    return item
        return None

    def is_cut(self, ranking: RowStep | None) -> bool:
        is_asked_for = False
        for item in self.row_steps:
            if item is ranking and isinstance(item.step, TopRowsStep):
                is_asked_for = True
            elif item.left_rows_out and not (
                # "The highest order in the South": the filter is part of the question.
                is_asked_for
                and isinstance(item.step, (FilterRowsStep, DeduplicateStep))
            ):
                return True
        return False

    def filtered_from(self) -> int | None:
        rows = None
        for item in self.row_steps:
            if isinstance(item.step, FilterRowsStep):
                rows = item.count.input_rows
            elif item.left_rows_out:
                break
        return rows


def _read_history(
    recipe: NativeRecipe,
    step_metrics: tuple[StepMetrics, ...],
    columns: tuple[PlanColumn, ...],
) -> _History:
    steps = {step.output_alias: step for step in recipe.steps}
    inputs = {item.alias: item for item in recipe.inputs}
    counts = {item.step_id: item for item in step_metrics}
    history = _History(
        {column.key: _Origin(frozenset({column.key})) for column in columns}
    )
    alias = recipe.result_alias
    while (step := steps.get(alias)) is not None:
        count = counts[step.step_id]
        left_rows_out = count.removed_rows > 0
        match step:
            case AggregateStep() | PivotStep():
                history.source = step
                return history
            case FilterRowsStep() | DeduplicateStep():
                history.row_steps.append(RowStep(step, count, left_rows_out))
            case SortRowsStep(keys=order) | TopRowsStep(order_by=order):
                sorted_by = history.column_for(order[0].column_key) if order else None
                history.row_steps.append(RowStep(step, count, left_rows_out, sorted_by))
            case DeriveColumnStep(output_column=column):
                if (name := history.column_for(column.key)) is not None:
                    history.calculated.append(name)
                history.go_back({column.key: step.referenced_columns}, changed=True)
            case FillMissingStep(rules=rules):
                history.go_back(
                    {rule.column_key: (rule.column_key,) for rule in rules},
                    changed=True,
                )
            case RenameColumnsStep(renames=renames):
                history.go_back(
                    {item.output_key: (item.source_key,) for item in renames}
                )
            case SelectColumnsStep():
                pass
            case JoinStep() if _keeps_the_meaning_of_rows(step):
                left, right = (
                    steps[side].expected_schema
                    if side in steps
                    else inputs[side].columns
                    for side in (step.left_alias, step.right_alias)
                )
                joined = join_output_schema(step, left, right)
                # The columns of the left table come first.
                names = {new.key: old.key for old, new in zip(left, joined)}
                history.go_back(
                    {
                        column.key: (
                            names.get(column.key, f"{step.right_alias}.{column.key}"),
                        )
                        for column in joined
                    }
                )
                alias = step.left_alias
                rows = (
                    counts[steps[alias].step_id].output_rows
                    if alias in steps
                    else inputs[alias].row_count
                )
                history.row_steps.append(RowStep(step, count, rows > count.output_rows))
                continue
            case _:
                return history
        alias = step.input_alias
    history.source = inputs.get(alias)
    return history


def _keeps_the_meaning_of_rows(step: JoinStep) -> bool:
    """Return whether each row still stands for one row of the left table."""

    if step.expected_cardinality not in {"one_to_one", "many_to_one"}:
        return False
    if step.join_type == "full":
        # This one adds rows. They only have a name if both tables share the column.
        return all(
            pair.left_column_key == pair.right_column_key for pair in step.keys
        )
    return step.join_type in {"inner", "left"}


# --------------------------------------------------------------------- names of rows


def _group_names(
    frame: pl.DataFrame,
    clear: Mapping[str, PlanColumn],
    columns: Iterable[str | None],
) -> tuple[PlanColumn, ...]:
    keys = list(columns)
    # More than two make the sentence too long. And without all of them, one name could
    # stand for several rows.
    if not 1 <= len(keys) <= 2 or not all(key in clear for key in keys):
        return ()
    if frame.select(keys).n_unique() < frame.height:
        return ()
    return tuple(clear[key] for key in keys)


def _sheet_names(
    history: _History,
    source: NativeInputTable,
    clear: Mapping[str, PlanColumn],
    number: str | None,
) -> tuple[PlanColumn, ...]:
    """Return the column that tells the rows of a sheet apart, such as the order.

    The whole sheet decides. If only the best order is left, its region looks unique
    too, and "North has the highest sales" would be about all orders in the North.
    """

    names = {
        column.key: clear[name]
        for column in source.columns
        if (name := history.column_for(column.key)) in clear
        and name != number
        and names_a_row(clear[name])
    }
    if not names:
        return ()
    sheet = pl.read_ipc(source.ipc_path, columns=list(names))
    for key in sorted(names, key=lambda key: "name" not in names[key].label.casefold()):
        if not sheet[key].null_count() and sheet[key].n_unique() == sheet.height:
            return (names[key],)
    return ()


def names_a_row(column: PlanColumn) -> bool:
    """Return whether a column of a sheet can be a name, and not an amount."""

    if column.data_type is PlanDataType.STRING or column.data_type in TEMPORAL_TYPES:
        return not _FREE_TEXT.search(column.label)
    return (
        column.data_type is not PlanDataType.BOOLEAN
        and _NAMES_A_ROW.search(column.label) is not None
    )


__all__ = [
    "MAX_LABEL_LENGTH",
    "TEMPORAL_TYPES",
    "RowStep",
    "TableFacts",
    "clean_label",
    "clear_columns",
    "find_facts",
    "names_a_row",
]
