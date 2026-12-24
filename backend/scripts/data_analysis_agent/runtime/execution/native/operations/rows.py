"""Operations that select or order rows: filter, sort, deduplicate.

9.5 rules implemented here:

* a null predicate result is false unless the plan selects another policy;
* sorting is stable with per-key direction and null placement;
* "first" and "last" in deduplication refer to a declared deterministic order —
  input order under `stable_input`, the declared sort keys otherwise.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TypeVar

import polars as pl

from ....models.plans import DeduplicateStep, FilterRowsStep, SortKey, SortRowsStep
from .. import semantics
from ..expression_compiler import compile_expression
from .base import Columns, Operation, register, require_columns


_Frame = TypeVar("_Frame", pl.LazyFrame, pl.DataFrame)


def sort_rows(frame: _Frame, keys: Sequence[SortKey]) -> _Frame:
    """Sort rows like a spreadsheet, so numbers in a text column keep their order.

    Rooms with a "14a" among them are text. They still run 1, 2, 10, 14a, and not
    1, 10, 14a, 2.
    """

    types = frame.collect_schema()
    by: list[pl.Expr] = []
    descending: list[bool] = []
    nulls_last: list[bool] = []
    for key in keys:
        column = pl.col(key.column_key)
        backwards = key.direction == "descending"
        if types[key.column_key] == pl.String:
            is_number = column.str.contains(semantics.NUMBER_IN_TEXT)
            number = pl.when(is_number).then(column).cast(pl.Float64, strict=False)
            by += [column.is_null(), number]
            descending += [key.nulls == "first", backwards]
            nulls_last += [True, not backwards]
        by.append(column)
        descending.append(backwards)
        nulls_last.append(key.nulls == "last")
    return frame.sort(
        by=by,
        descending=descending,
        nulls_last=nulls_last,
        maintain_order=semantics.SORT_IS_STABLE,
    )


# ------------------------------------------------------------------- filter


def _apply_filter(
    step: FilterRowsStep,
    frames: Mapping[str, pl.LazyFrame],
) -> pl.LazyFrame:
    frame = frames[step.input_alias]
    available = frame.collect_schema()
    predicate = compile_expression(step.predicate, available_columns=available)
    # `fill_null` states the policy outright instead of depending on how the
    # engine happens to treat a null mask.
    keep_null = step.null_predicate_policy == "include"
    return frame.filter(predicate.fill_null(keep_null))


def _filter_guards(
    step: FilterRowsStep,
    available: Columns,
) -> tuple[pl.Expr, ...]:
    if step.null_predicate_policy != "error":
        return ()
    predicate = compile_expression(step.predicate, available_columns=available)
    return (predicate.is_null().sum().alias("null_predicate_rows"),)


register(
    Operation(
        kind="filter_rows",
        apply=_apply_filter,
        guards=_filter_guards,
    )
)


# --------------------------------------------------------------------- sort


def _apply_sort(
    step: SortRowsStep,
    frames: Mapping[str, pl.LazyFrame],
) -> pl.LazyFrame:
    frame = frames[step.input_alias]
    available = frozenset(frame.collect_schema().names())
    require_columns(
        tuple(key.column_key for key in step.keys),
        available,
        step_id=step.step_id,
    )
    return sort_rows(frame, step.keys)


register(Operation(kind="sort_rows", apply=_apply_sort))


# -------------------------------------------------------------- deduplicate


def _apply_deduplicate(
    step: DeduplicateStep,
    frames: Mapping[str, pl.LazyFrame],
) -> pl.LazyFrame:
    frame = frames[step.input_alias]
    available = frozenset(frame.collect_schema().names())
    require_columns(step.key_columns, available, step_id=step.step_id)

    if step.order_policy == "sort_keys":
        require_columns(
            tuple(key.column_key for key in step.order_by),
            available,
            step_id=step.step_id,
        )
        # Sorting first makes "first" and "last" refer to the declared order
        # rather than to however the rows happened to arrive.
        frame = sort_rows(frame, step.order_by)

    # `keep="error"` is enforced by the guard below; the frame still has to
    # produce something, and keeping the first row is the harmless choice.
    keep = "first" if step.keep == "error" else step.keep
    return frame.unique(
        subset=list(step.key_columns),
        keep=keep,
        maintain_order=semantics.ROW_ORDER_IS_INPUT_ORDER,
    )


def _deduplicate_guards(
    step: DeduplicateStep,
    available: Columns,
) -> tuple[pl.Expr, ...]:
    if step.keep != "error":
        return ()
    # Rows that would be discarded: total minus the number of distinct keys.
    return (
        (pl.len() - pl.struct(list(step.key_columns)).n_unique())
        .alias("duplicate_rows"),
    )


register(
    Operation(
        kind="deduplicate",
        apply=_apply_deduplicate,
        guards=_deduplicate_guards,
    )
)


__all__ = ["sort_rows"]
