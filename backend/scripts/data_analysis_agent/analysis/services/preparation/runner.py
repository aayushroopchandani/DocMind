from __future__ import annotations

import asyncio
import hashlib
import json
import os
from dataclasses import asdict, dataclass, replace
from time import perf_counter
from typing import Any, Sequence

from scripts.data_analysis_agent.runtime.models.datasets import TabularDataset

from ...models import (
    DATASET_NORMALIZER_VERSION,
    AnalysisIssue,
    AnalysisRequirements,
    AugmentedEvidence,
    DatasetPreparationFailure,
    DatasetProfiles,
    EvidenceAssessment,
    EvidencePackage,
    IssueCode,
    IssueSeverity,
    IssueStage,
    MaterializationType,
    NormalizationResult,
    NormalizationStatus,
    NormalizedDatasetReference,
    PreparationFailureReason,
    PreparedDatasetAccessReference,
    ReadinessDecision,
)
from ...repositories import (
    DatasetRepository,
    DatasetRepositoryError,
    NormalizedDatasetRepository,
    NormalizedDatasetRepositoryError,
    NormalizedDatasetWrite,
)
from ...repositories.datasets import load_materialized_dataset_batch
from .recipe import (
    CleaningRecipe,
    build_cleaning_recipe,
    normalized_dataset_id,
    preparation_cache_key,
)
from .selection import SelectedDataset, select_preparation_evidence
from .transform import DeterministicDatasetTransformer, TransformOutput


from scripts.data_analysis_agent.runtime.observability.logging import (
    get_analysis_logger,
)


logger = get_analysis_logger(__name__)
DEFAULT_PREPARATION_CONCURRENCY = 4
MAX_PREPARATION_CONCURRENCY = 8


@dataclass(frozen=True, slots=True)
class PreparationRunOutcome:
    artifact: NormalizationResult
    warnings: tuple[AnalysisIssue, ...] = ()
    errors: tuple[AnalysisIssue, ...] = ()
    total_latency_ms: float = 0.0
    dataset_latencies_ms: tuple[float, ...] = ()


@dataclass(frozen=True, slots=True)
class _PreparedWork:
    dataset_id: str
    reference: NormalizedDatasetReference | None = None
    failure: DatasetPreparationFailure | None = None
    issue: AnalysisIssue | None = None
    warnings: tuple[AnalysisIssue, ...] = ()
    duration_ms: float = 0.0


def _input_signature(
    *,
    selected: tuple[SelectedDataset, ...],
    recipes: dict[str, CleaningRecipe],
    fact_ids: tuple[str, ...],
    derived_dataset_ids: tuple[str, ...],
) -> str:
    payload = {
        "normalizer_version": DATASET_NORMALIZER_VERSION,
        "datasets": sorted(
            (
                item.dataset.dataset_id,
                item.dataset.source_version,
                recipes[item.dataset.dataset_id].recipe_hash,
            )
            for item in selected
            if item.dataset.dataset_id in recipes
        ),
        "facts": sorted(fact_ids),
        "derived_datasets": sorted(derived_dataset_ids),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _failure(
    selected: SelectedDataset,
    *,
    reason: PreparationFailureReason,
    message: str,
    code: IssueCode,
    retryable: bool = False,
) -> _PreparedWork:
    dataset = selected.dataset
    return _PreparedWork(
        dataset_id=dataset.dataset_id,
        failure=DatasetPreparationFailure(
            dataset_id=dataset.dataset_id,
            source_version=dataset.source_version,
            table_id=dataset.table_id,
            document_id=dataset.document_id,
            requirement_ids=selected.requirement_ids,
            reason=reason,
            message=message,
            retryable=retryable,
        ),
        issue=AnalysisIssue(
            code=code,
            severity=IssueSeverity.ERROR,
            stage=IssueStage.PREPARATION,
            message=message,
            retryable=retryable,
            dataset_id=dataset.dataset_id,
            table_id=dataset.table_id,
            document_id=dataset.document_id,
        ),
    )


def _sheet_notice(
    selected: SelectedDataset,
    *,
    code: IssueCode,
    message: str,
) -> AnalysisIssue:
    dataset = selected.dataset
    return AnalysisIssue(
        code=code,
        severity=IssueSeverity.WARNING,
        stage=IssueStage.PREPARATION,
        message=message,
        dataset_id=dataset.dataset_id,
        table_id=dataset.table_id,
        document_id=dataset.document_id,
    )


def _identical_rows_notice(selected: SelectedDataset) -> AnalysisIssue | None:
    """Tell the user that their sheet repeats rows, because all of them count."""

    dataset = selected.dataset
    count = selected.profile.duplicate_row_count if selected.profile else 0
    # Values in a single column always repeat, so that says nothing.
    if dataset.source_type == "pdf_table" or not count or len(dataset.columns) < 2:
        return None
    where = dataset.range_a1 or dataset.title
    return _sheet_notice(
        selected,
        code=IssueCode.IDENTICAL_ROWS,
        message=(
            f"1 row in {where} is an exact copy of another row. It is counted "
            "unless you ask to leave duplicates out."
            if count == 1
            else f"{count:,} rows in {where} are exact copies of other rows. They "
            "are counted unless you ask to leave duplicates out."
        ),
    )


def _tables_to_leave_out(
    selected: tuple[SelectedDataset, ...],
    work: Sequence[_PreparedWork],
) -> frozenset[str]:
    """Find unreadable tables that the question doesn't seem to need.

    All tables of the open sheet go to the planner. A few loose cells next to the
    data mustn't stop a question about the data. When a table that matches the
    question can't be read, or when none matches, the run still stops.
    """

    ready = {item.dataset_id for item in work if item.reference is not None}
    needed = {
        item.dataset.dataset_id for item in selected if item.requirement_ids
    }
    if not needed or not needed <= ready:
        return frozenset()
    return frozenset(
        item.dataset.dataset_id
        for item in selected
        if item.dataset.dataset_id not in ready
        and item.dataset.source_type == "spreadsheet_range"
    )


def _cached_reference(
    *,
    cached: NormalizedDatasetReference | None,
    selected: SelectedDataset,
    recipe: CleaningRecipe,
    cache_key: str,
) -> NormalizedDatasetReference | None:
    if cached is None:
        return None
    dataset = selected.dataset
    if (
        cached.cache_key != cache_key
        or cached.normalizer_version != DATASET_NORMALIZER_VERSION
        or cached.recipe_hash != recipe.recipe_hash
        or cached.source_dataset_ids != (dataset.dataset_id,)
        or cached.source_versions != (dataset.source_version,)
        or cached.source_table_ids != (dataset.table_id,)
        or cached.document_id != dataset.document_id
        or cached.source_type != dataset.source_type
        or cached.materialization != recipe.materialization
    ):
        return None
    return cached.model_copy(
        update={
            "requirement_ids": selected.requirement_ids,
            "cache_hit": True,
        }
    )


def _reference(
    *,
    selected: SelectedDataset,
    recipe: CleaningRecipe,
    cache_key: str,
    transformed: TransformOutput,
    input_row_count: int,
) -> NormalizedDatasetReference:
    dataset = selected.dataset
    identifier = normalized_dataset_id(cache_key)
    passthrough = (
        recipe.materialization == MaterializationType.SOURCE_PASSTHROUGH
    )
    return NormalizedDatasetReference(
        normalized_dataset_id=identifier,
        cache_key=cache_key,
        recipe_hash=recipe.recipe_hash,
        materialization=recipe.materialization,
        source_dataset_ids=(dataset.dataset_id,),
        source_versions=(dataset.source_version,),
        source_table_ids=(dataset.table_id,),
        source_type=dataset.source_type,
        document_id=dataset.document_id,
        source_page_start=dataset.page_start,
        source_page_end=dataset.page_end,
        artifact_id=dataset.artifact_id,
        artifact_version_id=dataset.artifact_version_id,
        worksheet_id=dataset.worksheet_id,
        range_a1=dataset.range_a1,
        snapshot_hash=dataset.snapshot_hash,
        title=dataset.title,
        requirement_ids=selected.requirement_ids,
        columns=recipe.output_columns,
        input_column_count=len(dataset.columns),
        output_column_count=len(recipe.output_columns),
        input_row_count=input_row_count,
        retained_source_row_count=transformed.retained_source_row_count,
        output_row_count=(
            input_row_count if passthrough else len(transformed.rows)
        ),
        duplicate_row_count=transformed.duplicate_row_count,
        repeated_header_row_count=transformed.repeated_header_row_count,
        footnote_row_count=len(transformed.footnotes),
        total_or_subtotal_row_count=(
            transformed.total_or_subtotal_row_count
        ),
        numeric_parse_failure_count=(
            transformed.numeric_parse_failure_count
        ),
        period_parse_failure_count=transformed.period_parse_failure_count,
        quality_score_before=selected.profile.quality_score,
        quality_score_after=transformed.quality_score_after,
        transformations=transformed.transformations,
        validation_checks=transformed.validation_checks,
        access=PreparedDatasetAccessReference(
            provider=(
                dataset.access.provider
                if passthrough
                else "mongodb"
            ),
            collection=(
                dataset.access.collection
                if passthrough
                else "normalized_datasets"
            ),
            record_id=(
                dataset.access.record_id
                or dataset.access.table_id
                or dataset.table_id
                if passthrough
                else identifier
            ),
            artifact_version_id=(
                dataset.access.artifact_version_id if passthrough else None
            ),
            blob=dataset.access.blob if passthrough else None,
        ),
    )


class DatasetPreparationRunner:
    """Select, normalize, validate, persist and cache analysis-ready datasets."""

    def __init__(
        self,
        *,
        dataset_repository: DatasetRepository,
        normalized_repository: NormalizedDatasetRepository,
        transformer: DeterministicDatasetTransformer | None = None,
        max_concurrency: int | None = None,
    ) -> None:
        self._dataset_repository = dataset_repository
        self._normalized_repository = normalized_repository
        self._transformer = transformer or DeterministicDatasetTransformer()
        configured = max_concurrency
        if configured is None:
            try:
                configured = int(
                    os.getenv(
                        "DATA_ANALYSIS_PREPARATION_CONCURRENCY",
                        str(DEFAULT_PREPARATION_CONCURRENCY),
                    )
                )
            except ValueError:
                configured = DEFAULT_PREPARATION_CONCURRENCY
        self._max_concurrency = min(
            MAX_PREPARATION_CONCURRENCY,
            max(1, configured),
        )

    async def run(
        self,
        *,
        run_id: str,
        user_id: str,
        document_ids: Sequence[str],
        requirements: AnalysisRequirements,
        assessment: EvidenceAssessment,
        evidence: EvidencePackage,
        profiles: DatasetProfiles,
        augmented: AugmentedEvidence | None = None,
    ) -> PreparationRunOutcome:
        run_started = perf_counter()
        if assessment.decision != ReadinessDecision.READY:
            raise ValueError(
                "dataset preparation requires a final ready evidence assessment"
            )
        selection = select_preparation_evidence(
            requirements=requirements,
            assessment=assessment,
            evidence=evidence,
            profiles=profiles,
            augmented=augmented,
        )
        recipes: dict[str, CleaningRecipe] = {}
        preflight: dict[str, _PreparedWork] = {}
        for selected in selection.datasets:
            if selected.profile is None:
                preflight[selected.dataset.dataset_id] = _failure(
                    selected,
                    reason=PreparationFailureReason.INVALID_SOURCE,
                    message="The selected dataset has no compatible profile.",
                    code=IssueCode.DATASET_PREPARATION_FAILED,
                )
                continue
            recipes[selected.dataset.dataset_id] = build_cleaning_recipe(
                dataset=selected.dataset,
                profile=selected.profile,
            )

        fact_ids = tuple(item.fact_id for item in selection.facts)
        derived_dataset_ids = tuple(
            item.derived_dataset_id for item in selection.derived_datasets
        )
        signature = _input_signature(
            selected=selection.datasets,
            recipes=recipes,
            fact_ids=fact_ids,
            derived_dataset_ids=derived_dataset_ids,
        )
        if not selection.datasets:
            return PreparationRunOutcome(
                artifact=NormalizationResult(
                    run_id=run_id,
                    input_evidence_signature=signature,
                    status=NormalizationStatus.READY,
                    selected_fact_ids=fact_ids,
                    selected_derived_dataset_ids=derived_dataset_ids,
                    non_tabular_requirement_ids=(
                        selection.non_tabular_requirement_ids
                    ),
                    rejected_dataset_ids=selection.rejected_dataset_ids,
                    selected_dataset_count=0,
                    prepared_dataset_count=0,
                    cache_hit_count=0,
                    passthrough_count=0,
                    materialized_count=0,
                    total_input_rows=0,
                    total_output_rows=0,
                    can_analyze=True,
                ),
                total_latency_ms=round(
                    (perf_counter() - run_started) * 1000,
                    3,
                ),
            )

        cache_keys = {
            selected.dataset.dataset_id: preparation_cache_key(
                dataset_id=selected.dataset.dataset_id,
                source_version=selected.dataset.source_version,
                recipe_hash=recipes[selected.dataset.dataset_id].recipe_hash,
            )
            for selected in selection.datasets
            if selected.dataset.dataset_id in recipes
        }
        cache_task = asyncio.create_task(
            self._normalized_repository.load_many(
                user_id=user_id,
                cache_keys=tuple(cache_keys.values()),
            )
        )
        source_task = asyncio.create_task(
            load_materialized_dataset_batch(
                self._dataset_repository,
                user_id=user_id,
                document_ids=document_ids,
                datasets=tuple(item.dataset for item in selection.datasets),
            )
        )
        warnings: list[AnalysisIssue] = []
        errors: list[AnalysisIssue] = []
        try:
            cached = await cache_task
        except NormalizedDatasetRepositoryError:
            logger.exception("Prepared dataset cache read failed")
            cached = {}
            warnings.append(
                AnalysisIssue(
                    code=IssueCode.PREPARATION_CACHE_READ_FAILED,
                    severity=IssueSeverity.WARNING,
                    stage=IssueStage.PREPARATION,
                    message="Cached normalized datasets could not be read.",
                    retryable=True,
                )
            )
        try:
            materialized_batch = await source_task
        except DatasetRepositoryError:
            logger.exception("Preparation source rows could not be loaded")
            materialized_batch = None
            errors.append(
                AnalysisIssue(
                    code=IssueCode.PREPARATION_DATA_LOAD_FAILED,
                    severity=IssueSeverity.ERROR,
                    stage=IssueStage.PREPARATION,
                    message="Selected source rows could not be loaded.",
                    retryable=True,
                )
            )
        tables_by_id = {
            item.dataset_id: item
            for item in (
                materialized_batch.datasets if materialized_batch else ()
            )
        }
        invalid_dataset_ids = (
            materialized_batch.invalid_dataset_ids
            if materialized_batch
            else frozenset()
        )
        semaphore = asyncio.Semaphore(self._max_concurrency)

        async def prepare_one_unmeasured(
            selected: SelectedDataset,
        ) -> _PreparedWork:
            dataset = selected.dataset
            existing = preflight.get(dataset.dataset_id)
            if existing is not None:
                return existing
            if dataset.dataset_id in invalid_dataset_ids:
                return _failure(
                    selected,
                    reason=PreparationFailureReason.INVALID_SOURCE,
                    message="Selected source rows failed structural validation.",
                    code=IssueCode.DATASET_PREPARATION_FAILED,
                )
            recipe = recipes[dataset.dataset_id]
            table = tables_by_id.get(dataset.dataset_id)
            if table is None:
                return _failure(
                    selected,
                    reason=PreparationFailureReason.NOT_AVAILABLE,
                    message="Selected source rows are not available.",
                    code=IssueCode.DATASET_PREPARATION_FAILED,
                    retryable=True,
                )
            if (
                table.user_id != user_id
                or table.source_container_id != dataset.document_id
                or table.dataset_id != dataset.dataset_id
            ):
                return _failure(
                    selected,
                    reason=PreparationFailureReason.INVALID_SOURCE,
                    message="Selected source identity does not match the request.",
                    code=IssueCode.DATASET_PREPARATION_FAILED,
                )
            if table.source_version != dataset.source_version:
                return _failure(
                    selected,
                    reason=PreparationFailureReason.SOURCE_VERSION_MISMATCH,
                    message="The source table changed after evidence assessment.",
                    code=IssueCode.PREPARATION_VERSION_MISMATCH,
                    retryable=True,
                )
            cache_key = cache_keys[dataset.dataset_id]
            cache_reference = _cached_reference(
                cached=cached.get(cache_key),
                selected=selected,
                recipe=recipe,
                cache_key=cache_key,
            )
            if cache_reference is not None:
                return _PreparedWork(
                    dataset_id=dataset.dataset_id,
                    reference=cache_reference,
                )
            try:
                async with semaphore:
                    transformed = await asyncio.to_thread(
                        self._transformer.transform,
                        dataset=dataset,
                        profile=selected.profile,
                        table=table,
                        recipe=recipe,
                    )
                reference = _reference(
                    selected=selected,
                    recipe=recipe,
                    cache_key=cache_key,
                    transformed=transformed,
                    input_row_count=len(table.rows),
                )
            except (ValueError, TypeError):
                logger.exception(
                    "Dataset preparation failed for %s",
                    dataset.dataset_id,
                )
                return _failure(
                    selected,
                    reason=PreparationFailureReason.VALIDATION_FAILED,
                    message="Deterministic normalization validation failed.",
                    code=IssueCode.PREPARATION_VALIDATION_FAILED,
                )
            write = NormalizedDatasetWrite(
                reference=reference,
                rows=transformed.rows,
                lineage=tuple(asdict(item) for item in transformed.lineage),
                excluded_rows=tuple(
                    asdict(item) for item in transformed.excluded_rows
                ),
                footnotes=tuple(
                    asdict(item) for item in transformed.footnotes
                ),
            )
            try:
                await self._normalized_repository.save(
                    user_id=user_id,
                    value=write,
                )
            except NormalizedDatasetRepositoryError:
                logger.exception(
                    "Prepared dataset persistence failed for %s",
                    dataset.dataset_id,
                )
                if (
                    recipe.materialization
                    == MaterializationType.SOURCE_PASSTHROUGH
                ):
                    warning = AnalysisIssue(
                        code=IssueCode.PREPARATION_CACHE_WRITE_FAILED,
                        severity=IssueSeverity.WARNING,
                        stage=IssueStage.PREPARATION,
                        message=(
                            "Passthrough preparation metadata could not be cached."
                        ),
                        retryable=True,
                        dataset_id=dataset.dataset_id,
                        table_id=dataset.table_id,
                        document_id=dataset.document_id,
                    )
                    return _PreparedWork(
                        dataset_id=dataset.dataset_id,
                        reference=reference,
                        warnings=(warning,),
                    )
                return _failure(
                    selected,
                    reason=PreparationFailureReason.PERSISTENCE_FAILED,
                    message="Normalized rows could not be persisted.",
                    code=IssueCode.PREPARATION_CACHE_WRITE_FAILED,
                    retryable=True,
                )
            return _PreparedWork(
                dataset_id=dataset.dataset_id,
                reference=reference,
            )

        async def prepare_one(selected: SelectedDataset) -> _PreparedWork:
            started = perf_counter()
            value = await prepare_one_unmeasured(selected)
            return replace(
                value,
                duration_ms=round((perf_counter() - started) * 1000, 3),
            )

        work = await asyncio.gather(
            *(prepare_one(item) for item in selection.datasets)
        )
        left_out = _tables_to_leave_out(selection.datasets, work)
        for selected in selection.datasets:
            if selected.dataset.dataset_id in left_out:
                where = selected.dataset.range_a1 or selected.dataset.title
                warnings.append(
                    _sheet_notice(
                        selected,
                        code=IssueCode.SHEET_TABLE_LEFT_OUT,
                        message=(
                            f"The cells in {where} couldn't be read as a table, "
                            "so they were left out."
                        ),
                    )
                )
            elif notice := _identical_rows_notice(selected):
                warnings.append(notice)
        work = [item for item in work if item.dataset_id not in left_out]
        references = tuple(
            item.reference for item in work if item.reference is not None
        )
        failures = tuple(
            item.failure for item in work if item.failure is not None
        )
        errors.extend(item.issue for item in work if item.issue is not None)
        warnings.extend(
            warning for item in work for warning in item.warnings
        )
        status = (
            NormalizationStatus.READY
            if not failures
            else NormalizationStatus.FAILED
            if not references
            else NormalizationStatus.PARTIAL
        )
        artifact = NormalizationResult(
            run_id=run_id,
            input_evidence_signature=signature,
            status=status,
            datasets=references,
            selected_fact_ids=fact_ids,
            selected_derived_dataset_ids=derived_dataset_ids,
            non_tabular_requirement_ids=selection.non_tabular_requirement_ids,
            rejected_dataset_ids=(
                *selection.rejected_dataset_ids,
                *sorted(left_out),
            ),
            failures=failures,
            selected_dataset_count=len(work),
            prepared_dataset_count=len(references),
            cache_hit_count=sum(item.cache_hit for item in references),
            passthrough_count=sum(
                item.materialization
                == MaterializationType.SOURCE_PASSTHROUGH
                for item in references
            ),
            materialized_count=sum(
                item.materialization
                == MaterializationType.MATERIALIZED_DATASET
                for item in references
            ),
            total_input_rows=sum(item.input_row_count for item in references),
            total_output_rows=sum(item.output_row_count for item in references),
            can_analyze=status == NormalizationStatus.READY,
        )
        return PreparationRunOutcome(
            artifact=artifact,
            warnings=tuple(warnings),
            errors=tuple(errors),
            total_latency_ms=round(
                (perf_counter() - run_started) * 1000,
                3,
            ),
            dataset_latencies_ms=tuple(item.duration_ms for item in work),
        )
