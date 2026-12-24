"""Read a column as numbers only if the plan calculates with it.

Sales can hold a "pending", and room numbers a "Lobby". In a total, these words are
empty cells. In a list or a group, they have to stay as the user wrote them. So the plan
decides how such a column is read. The same goes for a column with "$100" and "€200".
These are P32 and P35 in docs/known-problems.md.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping

from ..models.expressions import (
    CastExpression,
    ColumnExpression,
    Expression,
    ExpressionDataType,
    walk_expression,
)
from ..models.plans import (
    AggregateStep,
    DeriveColumnStep,
    FilterRowsStep,
    PivotStep,
    PlanDataType,
    PlanProposal,
    PlanStep,
    SortRowsStep,
    TopRowsStep,
    compute_input_signature,
    step_input_aliases,
)
from .canonicalization import canonicalize_proposal
from .context import PlanningContext


# The alias of a dataset and the key of a column in it.
_Column = tuple[str, str]

LABEL_TYPES = frozenset({PlanDataType.STRING, PlanDataType.PERIOD})


def read_columns_as_used(
    context: PlanningContext,
    proposal: PlanProposal,
    *,
    count_problems: Callable[[PlanningContext], int],
) -> PlanningContext:
    """Return the context with each column typed the way the plan uses it.

    Only the columns with other words or several currencies can change. They are text
    where the plan works with that, which `count_problems` tells.
    """

    types = {
        (dataset.alias, column.key): column.data_type
        for dataset in context.input_datasets
        for column in dataset.columns
    }
    mixed = {
        (dataset.alias, column.key)
        for dataset in context.dataset_summaries
        for column in dataset.columns
        if (column.odd_cells is not None or column.mixed_units is not None)
        and types[dataset.alias, column.key] not in LABEL_TYPES
    }
    if not mixed:
        return context

    def problems_with(columns: Collection[_Column]) -> int:
        return count_problems(read_as_text(context, columns))

    better_as_text = mixed - _sorted_or_converted(context, proposal, mixed)
    as_text = better_as_text
    problems = problems_with(as_text)
    for column in sorted(mixed):
        if problems and (left := problems_with(as_text ^ {column})) < problems:
            as_text, problems = as_text ^ {column}, left
    if problems and (left := problems_with(())) < problems:
        # Two columns can need each other, such as in "sales minus costs". So start with
        # numbers everywhere, and go back to text where the plan doesn't need them.
        as_text = set()
        for column in sorted(better_as_text):
            if problems_with(as_text | {column}) <= left:
                as_text.add(column)
    return read_as_text(context, as_text)


def read_as_text(
    context: PlanningContext,
    columns: Collection[_Column],
) -> PlanningContext:
    """Return the context with these columns as the user wrote them."""

    return _with_changes(
        context,
        {column: {"data_type": PlanDataType.STRING, "unit": None} for column in columns},
    )


def _with_changes(
    context: PlanningContext,
    changes: Mapping[_Column, Mapping[str, object]],
) -> PlanningContext:
    datasets = tuple(
        dataset.model_copy(
            update={
                "columns": tuple(
                    column.model_copy(update=changes.get((dataset.alias, column.key)))
                    for column in dataset.columns
                )
            }
        )
        for dataset in context.input_datasets
    )
    return context.model_copy(
        update={
            "input_datasets": datasets,
            "input_signature": compute_input_signature(datasets),
        }
    )


def _sorted_or_converted(
    context: PlanningContext,
    proposal: PlanProposal,
    columns: Collection[_Column],
) -> set[_Column]:
    """Return the columns that the plan sorts by or turns into numbers.

    Both also work with text, but then "pending" comes before the highest sale, and
    "$1,200" isn't a number. Groups are the exception: their names stay as they are,
    also when the plan sorts them.
    """

    # A step that keeps a column also keeps its unit, so a mark in the unit shows where
    # the column came from, even after it got a new name.
    marks = {f"column {index}": column for index, column in enumerate(columns)}
    marked = _with_changes(
        context,
        {column: {"unit": mark} for mark, column in marks.items()},
    )
    schemas = {dataset.alias: dataset.columns for dataset in marked.input_datasets}
    needed: set[str | None] = set()
    grouped: set[str | None] = set()
    converted: set[str | None] = set()
    for step in canonicalize_proposal(marked, proposal).steps:
        units = {
            column.key: column.unit
            for alias in step_input_aliases(step)
            for column in schemas.get(alias, ())
        }
        if isinstance(step, SortRowsStep):
            needed |= {units.get(key.column_key) for key in step.keys}
        elif isinstance(step, TopRowsStep):
            needed |= {units.get(key.column_key) for key in step.order_by}
            grouped |= {units.get(key) for key in step.group_by}
        elif isinstance(step, AggregateStep):
            grouped |= {units.get(key) for key in step.group_by}
        elif isinstance(step, PivotStep):
            grouped |= {units.get(key) for key in step.index_columns}
        converted |= {
            units.get(node.expression.column_key)
            for expression in _expressions(step)
            for node, _ in walk_expression(expression)
            if isinstance(node, CastExpression)
            and isinstance(node.expression, ColumnExpression)
            and node.target_type
            not in {ExpressionDataType.STRING, ExpressionDataType.PERIOD}
        }
        schemas[step.output_alias] = step.expected_schema
    return {
        marks[mark] for mark in (needed - grouped) | converted if mark in marks
    }


def _expressions(step: PlanStep) -> tuple[Expression, ...]:
    if isinstance(step, FilterRowsStep):
        return (step.predicate,)
    if isinstance(step, DeriveColumnStep):
        return (step.expression,)
    return ()


__all__ = ["LABEL_TYPES", "read_as_text", "read_columns_as_used"]
