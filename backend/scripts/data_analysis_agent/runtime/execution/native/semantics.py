"""The pinned semantic policy every native execution runs under (Phase 9.5).

The rule this module exists to enforce: *never rely on an engine default where
the default affects the result*. Polars has several, and they are not always the
answer a spreadsheet user expects. The clearest example is pivot — summing an
empty cell yields `0` while every other aggregation yields null, so "no rows
here" and "the rows here sum to zero" become indistinguishable. This policy pins
that to null and the compilers implement it explicitly.

`NATIVE_SEMANTICS_VERSION` is part of the execution key. Changing any value in
this module must bump it, so a cached result can never be reused under different
semantics (9.5 acceptance criteria).
"""

from __future__ import annotations

from typing import Final


NATIVE_SEMANTICS_VERSION: Final = "2.3"
"""2.0 widened the policy from five operations to the full native set. 2.1 counts the
days of a date like a spreadsheet, and reads labels such as `2025-02` as dates. 2.2
sorts numbers in a text column by their value. 2.3 adds top rows."""


# ---------------------------------------------------------------- global scope

TIMEZONE: Final = "UTC"
LOCALE: Final = "en-US"

DATE_INPUT_FORMAT: Final = "iso-8601"
"""Dates are parsed as ISO calendar dates only. Ambiguous regional forms such as
`03/04/2026` are rejected rather than guessed; Phase 7 normalization is where a
source's date convention is resolved."""

DATE_NUMBER_OF_1970: Final = 25_569
"""A number that becomes a date, or the other way round, counts the days since 1900,
like the cells of a sheet. Polars counts from 1970, which is this day in a sheet."""

LAST_DATE_NUMBER: Final = 2_958_465
"""31 December 9999, the last day that a sheet knows. The first one is number 1."""

PERIOD_AS_DATE: Final = "first_day"
"""A label such as `2025-02` or `2025 Q1` stands for the day on which it starts."""

DECIMAL_SCALE: Final = 6
"""Default scale for a derived numeric value with no declared rounding."""

ROUNDING_MODE: Final = "half_even"
"""Banker's rounding, so repeated aggregation does not drift upward."""

INTEGER_OVERFLOW_POLICY: Final = "widen_to_float"
"""Integer arithmetic that would exceed 64 bits widens rather than wrapping.
Silent wraparound is the one outcome a financial table must never produce."""

STRING_COMPARISON_IS_CASE_SENSITIVE: Final = True
STRING_NORMALIZATION: Final = "none"
"""Text is compared byte-for-byte. Case folding and Unicode normalization belong
to Phase 7, which knows the source's conventions; redoing it here would make the
same value compare differently depending on where it entered the pipeline."""

EMPTY_STRING_IS_NOT_NULL: Final = True
"""Phase 7 normalization already decided which markers mean "missing", so an
empty string that reaches the engine is an empty string, and a literal such as
`N/A` is text. The engine never re-derives missing-value markers."""

ALLOW_NON_FINITE_FLOATS: Final = False
"""NaN and infinity never reach a published result; they fail validation."""


# ------------------------------------------------------------- row ordering

SORT_IS_STABLE: Final = True
NULLS_SORT_LAST_DEFAULT: Final = True

NUMBER_IN_TEXT: Final = r"^-?\d+(?:\.\d+)?$"
"""Such a value in a text column is sorted by its value and before the words, as in a
spreadsheet. Text alone would put 10 before 2."""

ROW_ORDER_IS_INPUT_ORDER: Final = True
"""Every operation that has to break a tie — deduplication's keep-first and
keep-last, group ordering — resolves it by position in the input table. Polars'
`maintain_order=True` provides this without a materialized ordinal column, so
the engine asks for it explicitly everywhere it matters."""


TOP_ROWS_SKIP_BLANKS: Final = True
"""A row without a value in the first sort key is neither the highest nor the lowest."""


# --------------------------------------------------------- column collisions

JOIN_COLLISION_POLICY: Final = "explicit_suffix"
"""A column present on both sides of a join is renamed with the plan's declared
suffixes. Join keys with the same name on both sides coalesce into one column.
Any collision the suffixes fail to resolve fails the step."""

MAXIMUM_COLUMN_KEY_LENGTH: Final = 120


# ------------------------------------------------------------ missing values

PIVOT_EMPTY_CELL: Final = "null"
"""A pivot cell with no source rows is null for every aggregation, including
sum. Polars returns 0 for sum, which would make "no data" indistinguishable
from "sums to zero"."""

AGGREGATE_EMPTY_GROUP_SUM: Final = "null"
"""Same rule for an aggregate over a group whose values are all null."""


# ----------------------------------------------------------------- functions

AGGREGATE_FUNCTIONS: Final = (
    "count",
    "count_distinct",
    "sum",
    "mean",
    "median",
    "min",
    "max",
    "standard_deviation",
)
"""The closed list. Bounded quantiles are named by 9.5 but are not in the Phase
8 plan contract, so they are not accepted here either."""


def semantics_fingerprint() -> dict[str, object]:
    """Return the policy as canonical content for the execution key."""

    return {
        "native_semantics_version": NATIVE_SEMANTICS_VERSION,
        "timezone": TIMEZONE,
        "locale": LOCALE,
        "date_input_format": DATE_INPUT_FORMAT,
        "date_number_of_1970": DATE_NUMBER_OF_1970,
        "last_date_number": LAST_DATE_NUMBER,
        "period_as_date": PERIOD_AS_DATE,
        "decimal_scale": DECIMAL_SCALE,
        "rounding_mode": ROUNDING_MODE,
        "integer_overflow_policy": INTEGER_OVERFLOW_POLICY,
        "string_comparison_is_case_sensitive": STRING_COMPARISON_IS_CASE_SENSITIVE,
        "string_normalization": STRING_NORMALIZATION,
        "empty_string_is_not_null": EMPTY_STRING_IS_NOT_NULL,
        "allow_non_finite_floats": ALLOW_NON_FINITE_FLOATS,
        "sort_is_stable": SORT_IS_STABLE,
        "nulls_sort_last_default": NULLS_SORT_LAST_DEFAULT,
        "number_in_text": NUMBER_IN_TEXT,
        "row_order_is_input_order": ROW_ORDER_IS_INPUT_ORDER,
        "join_collision_policy": JOIN_COLLISION_POLICY,
        "maximum_column_key_length": MAXIMUM_COLUMN_KEY_LENGTH,
        "pivot_empty_cell": PIVOT_EMPTY_CELL,
        "aggregate_empty_group_sum": AGGREGATE_EMPTY_GROUP_SUM,
        "aggregate_functions": list(AGGREGATE_FUNCTIONS),
    }


__all__ = [
    "AGGREGATE_EMPTY_GROUP_SUM",
    "AGGREGATE_FUNCTIONS",
    "ALLOW_NON_FINITE_FLOATS",
    "DATE_INPUT_FORMAT",
    "DATE_NUMBER_OF_1970",
    "DECIMAL_SCALE",
    "EMPTY_STRING_IS_NOT_NULL",
    "INTEGER_OVERFLOW_POLICY",
    "JOIN_COLLISION_POLICY",
    "LAST_DATE_NUMBER",
    "LOCALE",
    "MAXIMUM_COLUMN_KEY_LENGTH",
    "NATIVE_SEMANTICS_VERSION",
    "NULLS_SORT_LAST_DEFAULT",
    "NUMBER_IN_TEXT",
    "PERIOD_AS_DATE",
    "PIVOT_EMPTY_CELL",
    "ROUNDING_MODE",
    "ROW_ORDER_IS_INPUT_ORDER",
    "SORT_IS_STABLE",
    "STRING_COMPARISON_IS_CASE_SENSITIVE",
    "STRING_NORMALIZATION",
    "TIMEZONE",
    "semantics_fingerprint",
]
