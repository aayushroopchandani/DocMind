"""Compile the typed expression AST into Polars expressions.

This is the only place where plan content becomes engine behaviour, so it is
written as a total function over the closed union: every node kind is handled
explicitly and an unknown node raises rather than falling through. There is no
string evaluation, no attribute lookup driven by plan content, and no function
registry keyed by a name the planner chose — a node can only reach an operator
that this module names literally.

The AST has already been schema-, type- and unit-checked by
`planning/expression_validation.py`. This module trusts those guarantees for
typing and re-checks only what affects runtime safety: column existence and
division-by-zero policy.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date

import polars as pl

from ...models.expressions import (
    BetweenExpression,
    BinaryExpression,
    BooleanExpression,
    CaseWhenExpression,
    CastExpression,
    CoalesceExpression,
    ColumnExpression,
    CompareExpression,
    DatePartExpression,
    DateTruncExpression,
    Expression,
    ExpressionDataType,
    LiteralExpression,
    NullCheckExpression,
    SetExpression,
    StringTransformExpression,
    UnaryExpression,
    expression_children,
)
from . import semantics


class ExpressionCompilationError(ValueError):
    """An expression cannot be compiled into a safe native expression."""


_EXPRESSION_DTYPE = {
    ExpressionDataType.STRING: pl.String,
    ExpressionDataType.INTEGER: pl.Int64,
    ExpressionDataType.NUMBER: pl.Float64,
    ExpressionDataType.DECIMAL: pl.Float64,
    ExpressionDataType.CURRENCY: pl.Float64,
    ExpressionDataType.PERCENTAGE: pl.Float64,
    ExpressionDataType.BOOLEAN: pl.Boolean,
    ExpressionDataType.DATE: pl.Date,
    ExpressionDataType.PERIOD: pl.String,
}

_DATE_PART = {
    "year": lambda expression: expression.dt.year(),
    "quarter": lambda expression: expression.dt.quarter(),
    "month": lambda expression: expression.dt.month(),
    "day": lambda expression: expression.dt.day(),
    "week": lambda expression: expression.dt.week(),
    "weekday": lambda expression: expression.dt.weekday(),
}

# The day on which a label starts. 2024-25 is a fiscal year, and 2024-12 a month.
_FIRST_DAYS = (
    (r"^(?:FY)?(\d{4})(?:-(?:1[3-9]|[2-9]\d))?$", "${1}-01-01"),
    (r"^(\d{4}-\d{2})$", "${1}-01"),
    (r"^(\d{4}) Q1$", "${1}-01-01"),
    (r"^(\d{4}) Q2$", "${1}-04-01"),
    (r"^(\d{4}) Q3$", "${1}-07-01"),
    (r"^(\d{4}) Q4$", "${1}-10-01"),
    (r"^(\d{4}-\d{2}-\d{2})[T ].*$", "${1}"),
)
# The labels that know a part of the date. 2025 Q1 has a quarter, but no month.
_KNOWS_MONTH = r"^(?:\d{4}|month)-(?:0[1-9]|1[0-2])"
_KNOWS_DAY = r"^\d{4}-\d{2}-\d{2}"
_KNOWS_PART = {
    "year": r"^(?:FY)?\d{4}",
    "quarter": rf"^\d{{4}} Q[1-4]$|{_KNOWS_MONTH}",
    "month": _KNOWS_MONTH,
    "week": _KNOWS_DAY,
    "weekday": _KNOWS_DAY,
    "day": _KNOWS_DAY,
}

# The label of a month, a quarter and so on.
_LABEL = {
    "year": lambda day: day.dt.strftime("%Y"),
    "quarter": lambda day: pl.format("{} Q{}", day.dt.year(), day.dt.quarter()),
    "month": lambda day: day.dt.strftime("%Y-%m"),
    "week": lambda day: day.dt.strftime("%Y-%m-%d"),
    "day": lambda day: day.dt.strftime("%Y-%m-%d"),
}

_TRUNC_INTERVAL = {
    "year": "1y",
    "quarter": "1q",
    "month": "1mo",
    "week": "1w",
    "day": "1d",
}

_STRING_TRANSFORM = {
    "trim": lambda expression: expression.str.strip_chars(),
    "lowercase": lambda expression: expression.str.to_lowercase(),
    "uppercase": lambda expression: expression.str.to_uppercase(),
    "length": lambda expression: expression.str.len_chars().cast(pl.Int64),
}


def compile_expression(
    expression: Expression,
    *,
    available_columns: Mapping[str, pl.DataType],
) -> pl.Expr:
    """Return the Polars expression for one validated AST node.

    The columns come with their types, because a date can also be stored as a number or
    as a label such as `2025-02`.
    """

    if isinstance(expression, ColumnExpression):
        if expression.column_key not in available_columns:
            raise ExpressionCompilationError(
                f"expression references unavailable column "
                f"'{expression.column_key}'"
            )
        return pl.col(expression.column_key)

    if isinstance(expression, LiteralExpression):
        return _literal(expression)

    def child(node: Expression) -> pl.Expr:
        return compile_expression(node, available_columns=available_columns)

    def type_of(value: pl.Expr) -> pl.DataType:
        columns = pl.LazyFrame(schema=dict(available_columns))
        return columns.select(value.alias("value")).collect_schema()["value"]

    if isinstance(expression, UnaryExpression):
        operand = child(expression.operand)
        if expression.operator == "negate":
            return -operand
        if expression.operator == "absolute":
            return operand.abs()
        return ~operand

    if isinstance(expression, BinaryExpression):
        return _binary(expression, child(expression.left), child(expression.right))

    if isinstance(expression, CompareExpression):
        return _compare(expression, child(expression.left), child(expression.right))

    if isinstance(expression, SetExpression):
        values = [_literal(item) for item in expression.values]
        membership = child(expression.expression).is_in(pl.concat_list(values))
        return membership if expression.operator == "in" else ~membership

    if isinstance(expression, BetweenExpression):
        subject = child(expression.expression)
        lower = child(expression.lower)
        upper = child(expression.upper)
        if expression.inclusive:
            return (subject >= lower) & (subject <= upper)
        return (subject > lower) & (subject < upper)

    if isinstance(expression, BooleanExpression):
        operands = [child(item) for item in expression.operands]
        combined = operands[0]
        for operand in operands[1:]:
            combined = (
                combined & operand
                if expression.operator == "and"
                else combined | operand
            )
        return combined

    if isinstance(expression, CaseWhenExpression):
        branches = list(expression.branches)
        chain = pl.when(child(branches[0].condition)).then(child(branches[0].result))
        for branch in branches[1:]:
            chain = chain.when(child(branch.condition)).then(child(branch.result))
        return chain.otherwise(child(expression.otherwise))

    if isinstance(expression, CoalesceExpression):
        return pl.coalesce([child(item) for item in expression.expressions])

    if isinstance(expression, CastExpression):
        source = child(expression.expression)
        dtype = polars_dtype_for(expression.target_type)
        strict = expression.failure_policy == "error"
        if dtype == pl.Date:
            return _to_date(source, type_of(source), strict=strict)
        if dtype.is_numeric() and type_of(source) == pl.Date:
            days = source.cast(pl.Int64) + semantics.DATE_NUMBER_OF_1970
            return days.cast(dtype, strict=strict)
        inner = expression.expression
        if dtype == pl.String and isinstance(inner, DateTruncExpression):
            return _LABEL[inner.granularity](source)
        return source.cast(dtype, strict=strict)

    if isinstance(expression, DatePartExpression):
        source = child(expression.expression)
        if type_of(source) == pl.String:
            known = source.str.contains(_KNOWS_PART[expression.part])
            # A month without a year is stored as "month-02". Any year does for it.
            with_year = source.str.replace(r"^month-", "2000-")
            source = pl.when(known).then(_first_day(with_year))
        return _DATE_PART[expression.part](source).cast(pl.Int64)

    if isinstance(expression, DateTruncExpression):
        source = child(expression.expression)
        if type_of(source) == pl.String:
            known = source.str.contains(_KNOWS_PART[expression.granularity])
            source = pl.when(known).then(_first_day(source))
        return source.dt.truncate(_TRUNC_INTERVAL[expression.granularity])

    if isinstance(expression, StringTransformExpression):
        return _STRING_TRANSFORM[expression.operation](child(expression.expression))

    if isinstance(expression, NullCheckExpression):
        subject = child(expression.expression)
        return (
            subject.is_null()
            if expression.operator == "is_null"
            else subject.is_not_null()
        )

    raise ExpressionCompilationError(
        f"unsupported expression node: {type(expression).__name__}"
    )


def _to_date(source: pl.Expr, dtype: pl.DataType, *, strict: bool) -> pl.Expr:
    if dtype == pl.String:
        return _first_day(source, strict=strict)
    if dtype.is_numeric():
        # The time of day comes after the point.
        days = source.cast(pl.Float64).floor()
        no_date = ~days.is_between(1, semantics.LAST_DATE_NUMBER)
        # Infinity makes the strict cast below fail, which is what the plan asked for.
        days = pl.when(no_date).then(math.inf if strict else None).otherwise(days)
        days = days - semantics.DATE_NUMBER_OF_1970
        return days.cast(pl.Int32, strict=strict).cast(pl.Date, strict=strict)
    return source.cast(pl.Date, strict=strict)


def _first_day(label: pl.Expr, *, strict: bool = False) -> pl.Expr:
    """Read a date, or the first day of a label such as 2025-02 or 2025 Q1."""

    for pattern, first_day in _FIRST_DAYS:
        label = label.str.replace(pattern, first_day)
    return label.str.to_date("%Y-%m-%d", strict=strict)


def polars_dtype_for(data_type: ExpressionDataType) -> pl.DataType:
    try:
        return _EXPRESSION_DTYPE[data_type]
    except KeyError:
        raise ExpressionCompilationError(
            f"literal type '{data_type.value}' has no native representation"
        ) from None


def _literal(expression: LiteralExpression) -> pl.Expr:
    dtype = polars_dtype_for(expression.data_type)
    value = expression.value
    if value is None:
        return pl.lit(None, dtype=dtype)
    if expression.data_type is ExpressionDataType.DATE and isinstance(value, str):
        try:
            value = date.fromisoformat(value)
        except ValueError:
            raise ExpressionCompilationError(
                "date literals must be ISO calendar dates"
            ) from None
    return pl.lit(value, dtype=dtype)


def _binary(
    expression: BinaryExpression,
    left: pl.Expr,
    right: pl.Expr,
) -> pl.Expr:
    operator = expression.operator
    if operator == "add":
        return left + right
    if operator == "subtract":
        return left - right
    if operator == "multiply":
        return left * right
    if operator == "modulo":
        # Guard the divisor so a zero modulus yields null instead of an engine
        # level error that would abort the whole stage.
        return pl.when(right == 0).then(None).otherwise(left % right)
    if operator == "safe_divide":
        return _safe_divide(expression, left, right)
    raise ExpressionCompilationError(f"unsupported arithmetic operator '{operator}'")


def _safe_divide(
    expression: BinaryExpression,
    left: pl.Expr,
    right: pl.Expr,
) -> pl.Expr:
    policy = expression.zero_division
    quotient = left / right
    if policy == "null":
        return pl.when(right == 0).then(None).otherwise(quotient)
    if policy == "zero":
        return pl.when(right == 0).then(pl.lit(0.0, dtype=pl.Float64)).otherwise(
            quotient
        )
    if policy == "error":
        # There is no way to raise from inside a Polars expression, so the
        # divisor is checked as a stage precondition instead. See
        # `operations.columns` and the engine's guard batch.
        return quotient
    raise ExpressionCompilationError(
        "safe_divide requires an explicit zero_division policy"
    )


def _compare(
    expression: CompareExpression,
    left: pl.Expr,
    right: pl.Expr,
) -> pl.Expr:
    operator = expression.operator
    if operator == "equal":
        return left == right
    if operator == "not_equal":
        return left != right
    if operator == "greater_than":
        return left > right
    if operator == "greater_than_or_equal":
        return left >= right
    if operator == "less_than":
        return left < right
    if operator == "less_than_or_equal":
        return left <= right
    if operator == "contains":
        # `literal=True` keeps the operand a plain substring; without it the
        # planner's text would be compiled as a regular expression.
        return left.str.contains(right, literal=True)
    if operator == "starts_with":
        return left.str.starts_with(right)
    if operator == "ends_with":
        return left.str.ends_with(right)
    raise ExpressionCompilationError(f"unsupported comparison operator '{operator}'")


def strict_zero_divisors(expression: Expression) -> tuple[Expression, ...]:
    """Return every divisor whose plan demands an error on division by zero."""

    if isinstance(expression, BinaryExpression):
        found: list[Expression] = []
        if expression.operator == "safe_divide" and expression.zero_division == "error":
            found.append(expression.right)
        found.extend(strict_zero_divisors(expression.left))
        found.extend(strict_zero_divisors(expression.right))
        return tuple(found)
    return tuple(
        divisor
        for child in expression_children(expression)
        for divisor in strict_zero_divisors(child)
    )


__all__ = [
    "ExpressionCompilationError",
    "compile_expression",
    "polars_dtype_for",
    "strict_zero_divisors",
]
