"""Bounded preview rows (Phase 9.9.1).

A preview is the only place real cell values leave the execution boundary, so it is
deliberately small: a fixed row and cell cap, because 9.9.4 keeps full tables out of
MongoDB and SSE.

It goes to the page of the user who asked, and nowhere else. So it shows their own order
numbers and phone numbers, which used to read "[redacted]" (P38 in
docs/known-problems.md). A new reader that sends it to an AI or writes it to a log has
to pass it through the privacy gateway first.

Text is also neutralized against formula injection, because a preview can be
rendered into a spreadsheet-like grid and a value beginning with `=` should
never become live there.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import polars as pl
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from ....runtime.models.plans import PlanColumn, PlanDataType
from ...formulas.safety import as_shown_text
from .sentences import Part


MAX_PREVIEW_ROWS = 20
MAX_PREVIEW_CELLS = 400
MAX_PREVIEW_TEXT = 120

MAX_PREVIEW_BYTES = 1024 * 1024
"""Download cap for a stored preview member.

The caps above bound a preview to roughly 400 short cells, so a megabyte is
generous by an order of magnitude. It exists so a read path can never be talked
into pulling an unbounded object by a reference that claims to be a preview.
"""


class SentencePart(BaseModel):
    """Some words of the sentence above the table, or a value from the table.

    A value has the data type of its column, so the page writes it exactly like the
    table. Words have none.
    """

    value: JsonValue
    data_type: PlanDataType | None = None

    model_config = ConfigDict(extra="ignore", frozen=True)


class ResultPreview(BaseModel):
    """The shape of a stored `result.preview.json`, for readers.

    It lives beside :func:`build_preview` so the writer and the reader cannot
    drift apart unnoticed; a test asserts one parses the other.

    The caps are re-applied on read. They were already enforced when the
    document was written, but a read path that trusts stored bytes to still be
    bounded is a read path that can be handed an unbounded one.

    `extra="ignore"` rather than the codebase's usual `forbid`: a preview
    published by a newer format version should degrade to the fields this
    reader understands, not fail the whole request for a result that is
    otherwise perfectly readable. Older ones also say which columns were hidden, and the
    ones from before P21 have no sentence.
    """

    row_count: int = Field(ge=0)
    preview_row_count: int = Field(ge=0, le=MAX_PREVIEW_ROWS)
    truncated: bool = False
    columns: tuple[str, ...] = Field(default=(), max_length=500)
    rows: tuple[dict[str, JsonValue], ...] = Field(
        default=(),
        max_length=MAX_PREVIEW_ROWS,
    )
    sentence: tuple[SentencePart, ...] = Field(default=(), max_length=40)

    model_config = ConfigDict(extra="ignore", frozen=True)


def build_preview(
    frame: pl.DataFrame,
    columns: tuple[PlanColumn, ...],
    *,
    sentence: tuple[Part, ...] = (),
    max_rows: int = MAX_PREVIEW_ROWS,
) -> dict[str, Any]:
    """Return a bounded preview of `frame`, with the sentence above it."""

    row_budget = max(0, min(max_rows, MAX_PREVIEW_ROWS))
    if columns:
        row_budget = min(row_budget, MAX_PREVIEW_CELLS // len(columns) or 1)
    head = frame.head(row_budget)
    keys = [column.key for column in columns]

    return {
        "row_count": frame.height,
        "preview_row_count": head.height,
        "truncated": frame.height > head.height,
        "columns": keys,
        "rows": [
            {key: shown_value(row[key]) for key in keys}
            for row in head.iter_rows(named=True)
        ],
        "sentence": [
            {
                "value": value if data_type is None else shown_value(value),
                "data_type": data_type,
            }
            for value, data_type in sentence
        ],
    }


def shown_value(value: Any) -> Any:
    """Return a value of the result as the page gets it. A chart uses this as well."""

    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, str):
        # A preview may be rendered in a grid; a leading `=` must not go live.
        return as_shown_text(value[:MAX_PREVIEW_TEXT])
    if isinstance(value, (int, float, bool)):
        return value
    return str(value)[:MAX_PREVIEW_TEXT]


__all__ = [
    "ResultPreview",
    "SentencePart",
    "MAX_PREVIEW_BYTES",
    "MAX_PREVIEW_CELLS",
    "MAX_PREVIEW_ROWS",
    "MAX_PREVIEW_TEXT",
    "build_preview",
    "shown_value",
]
