"""Write resolved input rows to Arrow IPC for the engine to read.

Staging happens in the parent, where the rows already are, so the child process
only ever receives file paths. Types come from the plan's declared schema rather
than from inference, which is what keeps a column of all-null values, or a
column of integers that happens to look like a date, from changing shape between
one run and its replay.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import date
from pathlib import Path
from typing import Any, Sequence

import polars as pl

from scripts.data_analysis_agent.analysis.services.profiling.inference import (
    parse_period,
)
from scripts.data_analysis_agent.written_numbers import read_number

from ...models.plans import PlanColumn, PlanDataType
from .schema import frame_schema


_INT64_LIMIT = 2**63
# The words that make the profiler call a column yes/no. A sheet that needs no
# cleaning still holds the words themselves.
_BOOLEAN_WORDS = {
    "true": True,
    "yes": True,
    "y": True,
    "false": False,
    "no": False,
    "n": False,
}


class StagingError(ValueError):
    """Resolved rows cannot be represented under the declared schema."""


def build_frame(
    columns: tuple[PlanColumn, ...],
    rows: Sequence[dict[str, Any]],
    *,
    odd_columns: Collection[str] = (),
) -> pl.DataFrame:
    """Return a typed frame for `rows` under the declared logical schema.

    `odd_columns` are known to hold a few other words, such as "pending" among the
    sales. The user gets a note about them, so they can count as empty cells.
    """

    schema = frame_schema(columns)
    data = {
        column.key: [
            _coerce(row.get(column.key), column, may_be_odd=column.key in odd_columns)
            for row in rows
        ]
        for column in columns
    }
    try:
        return pl.DataFrame(data, schema=schema, strict=False)
    except (pl.exceptions.PolarsError, TypeError, ValueError) as exc:
        raise StagingError(
            f"input rows do not fit the declared schema: {exc}"
        ) from exc


def write_ipc(
    columns: tuple[PlanColumn, ...],
    rows: Sequence[dict[str, Any]],
    *,
    path: Path,
    odd_columns: Collection[str] = (),
) -> int:
    """Stage one input table and return its size in bytes."""

    frame = build_frame(columns, rows, odd_columns=odd_columns)
    frame.write_ipc(path, compression="zstd")
    return path.stat().st_size


def _coerce(value: Any, column: PlanColumn, *, may_be_odd: bool) -> Any:
    """Normalize a stored JSON value into its declared logical type.

    A value that can't be read is never left blank without anyone knowing. The
    calculation would still finish, and its totals would be wrong.
    """

    if value is None or value == "":
        # Phase 7 already decided which markers mean "missing"; an empty string
        # surviving to here is an empty cell, not a sentinel to reinterpret.
        return None if value is None else _empty(column)
    if column.data_type == PlanDataType.DATE:
        found, expected = _as_date(value, column.label), "date"
    elif column.data_type == PlanDataType.BOOLEAN:
        found, expected = _as_boolean(value), "yes or no"
    elif column.data_type == PlanDataType.INTEGER:
        found, expected = _as_whole_number(value, unit=column.unit), "whole number"
    elif column.data_type in _NUMERIC:
        found, expected = _as_number(value, unit=column.unit), "number"
    else:
        return value if isinstance(value, str) else _as_text(value)
    if found is None and not may_be_odd:
        article = "" if expected == "yes or no" else "a "
        raise StagingError(
            f"The column '{column.label}' has a value that can't be read as "
            f"{article}{expected}."
        )
    return found


_NUMERIC = frozenset(
    {
        PlanDataType.NUMBER,
        PlanDataType.DECIMAL,
        PlanDataType.CURRENCY,
        PlanDataType.PERCENTAGE,
    }
)


def _empty(column: PlanColumn) -> Any:
    # An empty string is a real value for text columns and missing for others.
    return "" if column.data_type in {PlanDataType.STRING, PlanDataType.PERIOD} else None


def _as_number(value: Any, *, unit: str | None) -> float | None:
    number = read_number(value, unit=unit)
    return None if number is None else float(number)


def _as_whole_number(value: Any, *, unit: str | None) -> int | None:
    number = read_number(value, unit=unit)
    if number is None or number != int(number):
        return None
    return int(number) if -_INT64_LIMIT <= number < _INT64_LIMIT else None


def _as_boolean(value: Any) -> bool | None:
    if isinstance(value, str):
        return _BOOLEAN_WORDS.get(value.strip().casefold())
    return value if isinstance(value, bool) else None


def _as_date(value: Any, label: str) -> date | None:
    period = parse_period(value, label=label)
    if period is None or period.format != "date":
        return None
    return date.fromisoformat(period.label)


def _as_text(value: Any) -> str:
    """Write a value like a sheet does, so 101 and TRUE, not 101.0 and True."""

    if isinstance(value, bool):
        return str(value).upper()
    return f"{value:.15g}" if isinstance(value, float) else str(value)


__all__ = ["StagingError", "build_frame", "write_ipc"]
