from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from scripts.data_analysis_agent.runtime.models.datasets import (
    DatasetColumn,
    DatasetSourceType,
    PdfTableLocator,
    TabularDataset,
)

from ...models import (
    ColumnProfile,
    ProfileQualityWarning,
    ProfiledDataType,
    SemanticRole,
    TableOrientation,
)
from .inference import (
    is_missing,
    normalize_text,
    observe_value,
    parse_period,
)
from .rules import FOOTNOTE_RE, METRIC_LABEL_RE, NUMERIC_TYPES, TOTAL_RE
from .statistics import rounded
from ..units import table_unit_hint


@dataclass(frozen=True, slots=True)
class RowFeatures:
    duplicate_count: int
    repeated_header_count: int
    total_or_subtotal_count: int
    footnote_like_count: int
    # Repeated headers and footnotes, which aren't part of the data.
    layout_rows: frozenset[int] = frozenset()


def _row_digest(row: dict[str, Any]) -> bytes:
    encoded = json.dumps(
        row,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).digest()


def _duplicate_count(rows: Sequence[dict[str, Any]]) -> int:
    seen: set[bytes] = set()
    duplicates = 0
    for row in rows:
        digest = _row_digest(row)
        if digest in seen:
            duplicates += 1
        else:
            seen.add(digest)
    return duplicates


def _row_labels(row: dict[str, Any], columns: Sequence[DatasetColumn]) -> list[str]:
    return [
        normalize_text(row.get(column.key))
        for column in columns
        if not is_missing(row.get(column.key))
    ]


def every_row_counts(table: TabularDataset) -> bool:
    """Tell whether the rows are what the user entered, as in a spreadsheet.

    A PDF table is cut out of a page, so some of its rows are only layout. In a
    spreadsheet, two identical sales are two sales. A row with a number in it is
    never left out there, or a total would be wrong without any warning.
    """

    source_type = getattr(table, "source_type", DatasetSourceType.PDF_TABLE)
    return source_type != DatasetSourceType.PDF_TABLE


def table_unit(table: TabularDataset) -> str | None:
    """Return the unit that the title and the names of a PDF table give all its numbers.

    In a sheet, "Sales ($)" says nothing about the units sold in the next column.
    """

    if every_row_counts(table):
        return None
    return table_unit_hint(table.title, *(column.label for column in table.columns))


def is_blank_row(row: dict[str, Any], table: TabularDataset) -> bool:
    """Tell whether a spreadsheet row is only a gap between other rows.

    With a single column, an empty cell is a missing value and not a gap.
    """

    return (
        every_row_counts(table)
        and len(table.columns) > 1
        and not _row_labels(row, table.columns)
    )


def is_repeated_header_row(row: dict[str, Any], table: TabularDataset) -> bool:
    matched = 0
    others: list[tuple[DatasetColumn, Any]] = []
    for column in table.columns:
        value = row.get(column.key)
        if is_missing(value):
            continue
        normalized = normalize_text(value).casefold()
        if normalized in {
            normalize_text(column.key).casefold(),
            normalize_text(column.label).casefold(),
        }:
            matched += 1
        else:
            others.append((column, value))
    present = matched + len(others)
    if present < 2 or (matched / present) < 0.60:
        return False
    return not every_row_counts(table) or not any(
        (observation := observe_value(value, label=column.label)) is not None
        and observation.numeric is not None
        for column, value in others
    )


def is_footnote_row(row: dict[str, Any], table: TabularDataset) -> bool:
    labels = _row_labels(row, table.columns)
    if not labels or not FOOTNOTE_RE.search(" ".join(labels)):
        return False
    # In a spreadsheet, "Note 10" can be a phone with its sales next to it. A real
    # note sits alone in its row.
    is_alone = len(labels) == 1 and len(table.columns) > 1
    return is_alone or not every_row_counts(table)


def analyze_rows(table: TabularDataset) -> RowFeatures:
    repeated_headers = 0
    total_rows = 0
    footnote_rows = 0
    layout_rows: set[int] = set()
    data_rows: list[dict[str, Any]] = []
    for index, row in enumerate(table.rows):
        labels = _row_labels(row, table.columns)
        is_header = is_repeated_header_row(row, table)
        is_footnote = is_footnote_row(row, table)
        if is_header:
            repeated_headers += 1
        if any(TOTAL_RE.search(value) for value in labels):
            total_rows += 1
        if is_footnote:
            footnote_rows += 1
        if is_header or is_footnote:
            layout_rows.add(index)
        elif not is_blank_row(row, table):
            data_rows.append(row)
    return RowFeatures(
        duplicate_count=_duplicate_count(
            data_rows if every_row_counts(table) else table.rows
        ),
        repeated_header_count=repeated_headers,
        total_or_subtotal_count=total_rows,
        footnote_like_count=footnote_rows,
        layout_rows=frozenset(layout_rows),
    )


def _metric_row_ratio(table: TabularDataset) -> float:
    if not table.rows or not table.columns:
        return 0.0
    first_key = table.columns[0].key
    populated = [
        normalize_text(row.get(first_key))
        for row in table.rows
        if not is_missing(row.get(first_key))
    ]
    if not populated:
        return 0.0
    return sum(bool(METRIC_LABEL_RE.search(value)) for value in populated) / len(
        populated
    )


def infer_orientation(
    *,
    table: TabularDataset,
    profiles: Sequence[ColumnProfile],
    row_features: RowFeatures,
) -> tuple[TableOrientation, bool]:
    period_header_count = sum(
        parse_period(column.label, label=column.label) is not None
        for column in table.columns
    )
    periods_in_headers = period_header_count >= 2
    numeric_columns = sum(
        profile.inferred_type in NUMERIC_TYPES for profile in profiles
    )
    textual_columns = sum(
        profile.inferred_type in {ProfiledDataType.STRING, ProfiledDataType.MIXED}
        for profile in profiles
    )
    if periods_in_headers:
        return TableOrientation.WIDE_TIME_SERIES, True
    if len(profiles) >= 3 and _metric_row_ratio(table) >= 0.50:
        return TableOrientation.TRANSPOSED, False
    if row_features.total_or_subtotal_count and len(table.rows) <= 15:
        return TableOrientation.SUMMARY, False
    if (
        len(profiles) == 2
        and _metric_row_ratio(table) >= 0.35
        and profiles[0].semantic_role
        in {
            SemanticRole.CATEGORY,
            SemanticRole.DIMENSION,
            SemanticRole.IDENTIFIER,
        }
    ):
        return TableOrientation.KEY_VALUE, False
    if numeric_columns == 0 and textual_columns == len(profiles):
        return TableOrientation.PRIMARILY_TEXTUAL, False
    locator = getattr(table, "locator", None)
    continuation = (
        isinstance(locator, PdfTableLocator)
        and locator.page_end > locator.page_start
    ) or (
        locator is None
        and (
            getattr(table, "page_end", 1) > getattr(table, "page_start", 1)
            or len(getattr(table, "source_fragments", ())) > 1
        )
    )
    if continuation:
        return TableOrientation.CONTINUATION, False
    metric_headers = sum(
        profile.inferred_type in NUMERIC_TYPES
        and bool(METRIC_LABEL_RE.search(profile.label))
        for profile in profiles
    )
    first_is_axis = bool(profiles) and profiles[0].semantic_role in {
        SemanticRole.CATEGORY,
        SemanticRole.DIMENSION,
        SemanticRole.IDENTIFIER,
    }
    if (
        len(profiles) >= 3
        and numeric_columns >= 2
        and first_is_axis
        and metric_headers < numeric_columns
    ):
        return TableOrientation.MATRIX, False
    if table.rows:
        return TableOrientation.ORDINARY_RECORDS, False
    return TableOrientation.UNKNOWN, False


def score_quality(
    *,
    row_count: int,
    profiles: Sequence[ColumnProfile],
    row_features: RowFeatures,
    orientation: TableOrientation,
) -> tuple[float, tuple[ProfileQualityWarning, ...], bool]:
    if row_count == 0:
        return 0.0, (ProfileQualityWarning.EMPTY_DATASET,), False

    warnings: list[ProfileQualityWarning] = []
    score = 1.0
    total_cells = row_count * len(profiles)
    missing_cells = sum(profile.missing_count for profile in profiles)
    missing_ratio = missing_cells / total_cells if total_cells else 1.0
    if missing_ratio >= 0.30:
        warnings.append(ProfileQualityWarning.HIGH_MISSINGNESS)
        score -= min(0.35, missing_ratio * 0.40)
    if row_features.duplicate_count:
        warnings.append(ProfileQualityWarning.DUPLICATE_ROWS)
        score -= min(0.20, (row_features.duplicate_count / row_count) * 0.25)
    mixed_count = sum(
        profile.inferred_type == ProfiledDataType.MIXED for profile in profiles
    )
    if mixed_count:
        warnings.append(ProfileQualityWarning.MIXED_COLUMN_TYPES)
        score -= min(0.20, (mixed_count / len(profiles)) * 0.20)
    mismatch_count = sum(
        "declared_type_mismatch" in profile.parsing_warnings for profile in profiles
    )
    if mismatch_count:
        warnings.append(ProfileQualityWarning.DECLARED_TYPE_MISMATCH)
        score -= min(0.15, (mismatch_count / len(profiles)) * 0.15)
    if row_features.repeated_header_count:
        warnings.append(ProfileQualityWarning.REPEATED_HEADER_ROWS)
        score -= min(
            0.10,
            (row_features.repeated_header_count / row_count) * 0.15,
        )
    informative = [profile for profile in profiles if profile.non_null_count]
    if not informative:
        warnings.append(ProfileQualityWarning.LOW_INFORMATION)
        score -= 0.50
    if orientation == TableOrientation.PRIMARILY_TEXTUAL:
        warnings.append(ProfileQualityWarning.PRIMARILY_TEXTUAL)
        score -= 0.10
    final_score = max(0.0, min(1.0, score))
    suitable = bool(informative) and final_score >= 0.45
    return rounded(final_score), tuple(warnings), suitable
