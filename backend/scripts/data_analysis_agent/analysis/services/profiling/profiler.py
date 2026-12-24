from __future__ import annotations

import re
from collections.abc import Collection, Sequence

from scripts.data_analysis_agent.runtime.models.datasets import (
    DatasetColumn,
    SpreadsheetRangeLocator,
    TabularDataset,
)
from scripts.data_analysis_agent.written_numbers import CURRENCIES

from ...models import (
    DATASET_PROFILER_VERSION,
    ColumnProfile,
    DatasetProfile,
    HydratedDatasetReference,
    MixedUnits,
    OddCells,
    ProfiledDataType,
    SemanticRole,
    StringColumnStatistics,
)
from .inference import ValueObservation, detect_unit, observe_value
from .rules import ID_LABEL_RE, METRIC_LABEL_RE, NUMERIC_TYPES, TEMPORAL_TYPES
from .shape import (
    analyze_rows,
    every_row_counts,
    infer_orientation,
    score_quality,
    table_unit,
)
from .statistics import (
    declared_type_matches,
    fits_type,
    infer_type,
    numeric_statistics,
    percentage,
    rounded,
    string_statistics,
    time_statistics,
)
from ..units import resolved_column_unit, unit_signature


_TIME_DIMENSION_LABEL_RE = re.compile(
    r"\b(?:date|year|fiscal|period|quarter|month|fy)\b",
    re.IGNORECASE,
)


def _semantic_role(
    *,
    column: DatasetColumn,
    inferred: ProfiledDataType,
    non_null_count: int,
    cardinality_ratio: float,
    string_profile: StringColumnStatistics | None,
    temporal_share: float,
) -> SemanticRole:
    label = f"{column.key} {column.label}"
    if inferred == ProfiledDataType.EMPTY:
        return SemanticRole.UNKNOWN
    if inferred == ProfiledDataType.BOOLEAN:
        return SemanticRole.BOOLEAN_FLAG
    if inferred in TEMPORAL_TYPES:
        return SemanticRole.TIME_PERIOD
    if temporal_share >= 0.50 and _TIME_DIMENSION_LABEL_RE.search(label):
        return SemanticRole.TIME_PERIOD
    if ID_LABEL_RE.search(label):
        return SemanticRole.IDENTIFIER
    if inferred in NUMERIC_TYPES:
        return SemanticRole.METRIC
    if string_profile is not None:
        if string_profile.possible_identifier:
            return SemanticRole.IDENTIFIER
        if string_profile.average_text_length >= 80:
            return SemanticRole.FREE_TEXT
        if string_profile.low_cardinality:
            return SemanticRole.CATEGORY
    if METRIC_LABEL_RE.search(label) and non_null_count:
        return SemanticRole.METRIC
    if inferred == ProfiledDataType.STRING or cardinality_ratio < 1:
        return SemanticRole.DIMENSION
    return SemanticRole.UNKNOWN


def _odd_cells(
    column: DatasetColumn,
    table: TabularDataset,
    odd: Sequence[tuple[int, ValueObservation]],
) -> OddCells | None:
    if not odd:
        return None
    first_row, _ = odd[0]
    return OddCells(
        count=len(odd),
        examples=tuple(dict.fromkeys(item.display[:240] for _, item in odd))[:3],
        first_cell=_cell(column, table, first_row),
    )


def _mixed_units(
    column: DatasetColumn,
    table: TabularDataset,
    found: Sequence[tuple[int, ValueObservation]],
) -> MixedUnits | None:
    """Look for two cells that can't be added up, such as "$100" and "€200"."""

    # In a column called "Sales ($)", a plain 100 is in dollars too.
    in_name = unit_signature(detect_unit(column.label) or column.unit).family
    usual = in_name if in_name in CURRENCIES else None
    first: dict[str | None, tuple[int, ValueObservation]] = {}
    for index, item in found:
        # 0 is the same in every currency.
        if item.numeric:
            first.setdefault(item.unit or usual, (index, item))
    currencies = [unit for unit in first if unit in CURRENCIES]
    if len(currencies) > 1:
        kind, pair = "currencies", currencies[:2]
    elif "percent" in first and len(first) > 1:
        other = next(unit for unit in first if unit != "percent")
        kind, pair = "percentages", ["percent", other]
    else:
        return None
    (_, one), (row, another) = (first[unit] for unit in pair)
    return MixedUnits(
        kind=kind,
        examples=(one.display[:240], another.display[:240]),
        numbers=(one.numeric, another.numeric),
        cell=_cell(column, table, row),
    )


def _cell(column: DatasetColumn, table: TabularDataset, row: int) -> str | None:
    """Return where a value stands in the sheet, such as C5."""

    locator = getattr(table, "locator", None)
    if not isinstance(locator, SpreadsheetRangeLocator) or column.source_index is None:
        return None
    return locator.cell(row_index=row, column_index=column.source_index)


def _column_profile(
    column: DatasetColumn,
    table: TabularDataset,
    *,
    unit_of_table: str | None,
    layout_rows: Collection[int],
) -> ColumnProfile:
    named_unit = resolved_column_unit(
        declared=column.unit,
        detected=detect_unit(column.label),
        table_hint=unit_of_table,
        is_measure=True,
    )
    found = [
        (index, observation)
        for index, row in enumerate(table.rows)
        if (
            observation := observe_value(
                row.get(column.key),
                label=column.label,
                unit=named_unit,
            )
        )
        is not None
    ]
    observations = [observation for _, observation in found]
    inferred, confidence = infer_type(
        observations,
        most_decide=every_row_counts(table),
    )
    examples: dict[str, str] = {}
    for item in observations:
        if len(examples) < 3 and fits_type(item, inferred):
            examples.setdefault(item.canonical, item.display)

    total_count = len(table.rows)
    non_null_count = len(observations)
    missing_count = total_count - non_null_count
    unique_count = len({item.canonical for item in observations})
    cardinality_ratio = unique_count / non_null_count if non_null_count else 0.0
    numeric_values = [
        item.numeric
        for item in observations
        if item.numeric is not None
        and (item.kind in NUMERIC_TYPES or inferred in NUMERIC_TYPES)
    ]
    string_profile = string_statistics(
        observations=observations,
        label=column.label,
        unique_count=unique_count,
    )
    parsing_warnings: list[str] = []
    if inferred == ProfiledDataType.MIXED:
        parsing_warnings.append("mixed_value_types")
    if not declared_type_matches(column.type, inferred):
        parsing_warnings.append("declared_type_mismatch")
    numeric_share = len(numeric_values) / non_null_count if non_null_count else 0.0
    temporal_share = (
        sum(item.period is not None for item in observations) / non_null_count
        if non_null_count
        else 0.0
    )
    if 0 < numeric_share < 0.90:
        parsing_warnings.append("partially_numeric")
    if 0 < temporal_share < 0.90:
        parsing_warnings.append("partially_temporal")

    role = _semantic_role(
        column=column,
        inferred=inferred,
        non_null_count=non_null_count,
        cardinality_ratio=cardinality_ratio,
        string_profile=string_profile,
        temporal_share=temporal_share,
    )
    mixed_units = _mixed_units(
        column,
        table,
        [(index, item) for index, item in found if index not in layout_rows],
    )
    detected_unit = resolved_column_unit(
        declared=column.unit,
        # Not the "million" in "5 million", because that is part of the number.
        detected=detect_unit(column.label, *(item.unit for item in observations[:5])),
        table_hint=unit_of_table,
        is_measure=(
            role == SemanticRole.METRIC
            or (
                numeric_share > 0
                and role
                not in {
                    SemanticRole.TIME_PERIOD,
                    SemanticRole.IDENTIFIER,
                    SemanticRole.BOOLEAN_FLAG,
                }
            )
        ),
    )
    return ColumnProfile(
        key=column.key,
        label=column.label,
        declared_type=column.type,
        inferred_type=inferred,
        semantic_role=role,
        total_count=total_count,
        non_null_count=non_null_count,
        missing_count=missing_count,
        missing_percentage=percentage(missing_count, total_count),
        unique_count=unique_count,
        cardinality_ratio=rounded(cardinality_ratio),
        example_values=tuple(examples.values()),
        # Neither dollars nor euros, but still "million" if the name says so.
        detected_unit=(
            detected_unit
            if mixed_units is None
            else unit_signature(named_unit).scale
        ),
        type_confidence=rounded(confidence),
        parsing_warnings=tuple(parsing_warnings),
        odd_cells=_odd_cells(
            column,
            table,
            [
                (index, item)
                for index, item in found
                if not fits_type(item, inferred) and index not in layout_rows
            ],
        ),
        mixed_units=mixed_units,
        numeric_statistics=numeric_statistics(numeric_values),
        time_statistics=time_statistics(observations),
        string_statistics=string_profile,
    )


class DeterministicDatasetProfiler:
    """Produce reproducible structural and quality metadata without an LLM."""

    version = DATASET_PROFILER_VERSION

    def profile(
        self,
        dataset: HydratedDatasetReference,
        table: TabularDataset,
    ) -> DatasetProfile:
        inferred_table_unit = table_unit(table)
        row_features = analyze_rows(table)
        columns = tuple(
            _column_profile(
                column,
                table,
                unit_of_table=inferred_table_unit,
                layout_rows=row_features.layout_rows,
            )
            for column in table.columns
        )
        orientation, periods_in_headers = infer_orientation(
            table=table,
            profiles=columns,
            row_features=row_features,
        )
        quality_score, quality_warnings, suitable = score_quality(
            row_count=len(table.rows),
            profiles=columns,
            row_features=row_features,
            orientation=orientation,
        )
        return DatasetProfile(
            dataset_id=dataset.dataset_id,
            source_version=dataset.source_version,
            profiler_version=self.version,
            table_id=dataset.table_id,
            document_id=dataset.document_id,
            title=table.title,
            row_count=len(table.rows),
            column_count=len(table.columns),
            is_empty=not table.rows,
            duplicate_row_count=row_features.duplicate_count,
            repeated_header_row_count=row_features.repeated_header_count,
            total_or_subtotal_row_count=row_features.total_or_subtotal_count,
            footnote_like_row_count=row_features.footnote_like_count,
            periods_in_headers=periods_in_headers,
            periods_in_rows=any(
                column.time_statistics is not None for column in columns
            ),
            orientation=orientation,
            quality_score=quality_score,
            quality_warnings=quality_warnings,
            suitable_for_analysis=suitable,
            columns=columns,
        )
