from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from pydantic import ValidationError

from scripts.data_analysis_agent.ai_service import (
    AI_SERVICE_BUSY,
    AI_SERVICE_REFUSED,
)
from scripts.data_analysis_agent.analysis.models import (
    AnalysisIssue,
    AnalysisRequirements,
    AugmentedEvidence,
    CoverageStatus,
    DatasetProfiles,
    EvidenceAssessment,
    EvidencePackage,
    HydratedDatasetReference,
    NormalizationResult,
    ReadinessDecision,
    RetrievalResult,
)
from scripts.data_analysis_agent.analysis.state import (
    AnalysisPhase,
    analysis_thread_config,
    create_analysis_state,
)
from scripts.data_analysis_agent.runtime.models import (
    NEEDS_MORE_DETAIL,
    AnalysisEventType,
    AnalysisRun,
    AnalysisRunOutcome,
    AnalysisRunPhase,
    DatasetHandle,
    DatasetColumn,
    DatasetColumnType,
    DatasetSourceType,
    MongoDatasetStorage,
    PdfTableLocator,
    RunIssueSummary,
    SpreadsheetRangeLocator,
    TokenUsage,
)
from scripts.data_analysis_agent.runtime.observability import (
    capture_llm_usage,
    total_token_usage,
)
from scripts.data_analysis_agent.runtime.privacy import privacy_scope

from .contracts import (
    CancellationCheck,
    NullPhase7ProgressReporter,
    Phase7ExecutionCancelled,
    Phase7ExecutionResult,
    Phase7InputError,
    Phase7PlanningArtifacts,
    Phase7Progress,
    Phase7ProgressReporter,
    StreamingAnalysisGraph,
)


_COULD_NOT_READ = "Something went wrong while reading your data."


async def _never_cancelled() -> bool:
    return False


def _deduplication_suffix(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:20]


def _phase(value: object) -> AnalysisPhase:
    if isinstance(value, AnalysisPhase):
        return value
    return AnalysisPhase(str(value))


def _artifact(model: type[Any], value: object) -> Any:
    """Avoid re-validating immutable artifacts already produced by the graph."""

    return value if isinstance(value, model) else model.model_validate(value)


def _issue_summaries(values: object) -> tuple[RunIssueSummary, ...]:
    if not isinstance(values, (list, tuple)):
        return ()
    issues: list[AnalysisIssue] = []
    for value in values:
        try:
            issues.append(AnalysisIssue.model_validate(value))
        except ValidationError:
            continue
    counts = Counter(
        (
            issue.code.value,
            " ".join(issue.message.split())[:500],
            issue.retryable,
        )
        for issue in issues
    )
    return tuple(
        RunIssueSummary(
            code=code,
            message=message or "The analysis pipeline reported an issue.",
            count=count,
            retryable=retryable,
        )
        for (code, message, retryable), count in sorted(counts.items())
    )[:100]


def _sheet_notes(handles: Sequence[DatasetHandle]) -> list[RunIssueSummary]:
    """Say which rows don't count, and how dates and numbers were read."""

    notes = []
    for handle in handles:
        locator = handle.locator
        if not isinstance(locator, SpreadsheetRangeLocator):
            continue
        cells = locator.range_a1.split("!")[-1]
        if count := locator.total_rows_excluded:
            what = "The total row" if count == 1 else f"{count:,} total rows"
            verb = "was" if count == 1 else "were"
            notes.append(
                RunIssueSummary(
                    code="total_rows_left_out",
                    message=f"{what} in {cells} {verb} left out, so that nothing "
                    "counts twice.",
                )
            )
        if locator.may_belong_above:
            notes.append(
                RunIssueSummary(
                    code="rows_below_empty_row",
                    message=f"The rows in {cells} come after an empty row, so they may "
                    "be missing from this answer.",
                )
            )
        if unclear := locator.unclear_date:
            day = date.fromisoformat(unclear.read_as)
            other_day = day.replace(month=day.day, day=day.month)
            notes.append(
                RunIssueSummary(
                    code="unclear_dates",
                    message=f"{unclear.written} can mean two days. It was read as "
                    f"{day.day} {day:%B %Y}. If that's wrong, write your dates like "
                    f"{other_day}.",
                )
            )
        if number := locator.unclear_number:
            notes.append(
                RunIssueSummary(
                    code="unclear_numbers",
                    message=f'"{number.written}" in {number.cell} can mean '
                    f"{number.read_as} or {number.other}. It was read as "
                    f"{number.read_as}. If that's wrong, write your numbers like "
                    f"{number.other}.",
                )
            )
    return notes


def _what_is_missing(final_state: Mapping[str, Any]) -> RunIssueSummary:
    """Say which parts of the question couldn't be matched to the data."""

    assessment = _artifact(EvidenceAssessment, final_state["evidence_assessment"])
    found = {
        item.requirement_id
        for item in assessment.coverage
        if item.status == CoverageStatus.SUPPORTED
    }
    try:
        requirements = _artifact(
            AnalysisRequirements,
            final_state.get("analysis_requirements"),
        ).requirements
    except ValidationError:
        requirements = ()
    names = ", ".join(
        dict.fromkeys(
            item.name
            for item in requirements
            if item.required and item.requirement_id not in found
        )
    )
    return RunIssueSummary(
        code=NEEDS_MORE_DETAIL,
        message=(
            f"I couldn't match this to your data for certain: {names[:300]}. Use the "
            "names from the document or sheet, or ask about something else in it."
            if names
            else "I couldn't tell what to calculate. Name the numbers you want to see, "
            "and what to group them by."
        ),
    )


def _system_error(
    *,
    code: str,
    message: str,
    retryable: bool,
) -> RunIssueSummary:
    return RunIssueSummary(
        code=code,
        message=message,
        retryable=retryable,
    )


def _pdf_dataset_handle(
    *,
    run: AnalysisRun,
    reference: HydratedDatasetReference,
) -> DatasetHandle:
    if reference.source_type != DatasetSourceType.PDF_TABLE.value:
        raise ValueError("only PDF evidence is dynamically catalogued")
    return DatasetHandle(
        dataset_id=reference.dataset_id,
        user_id=run.user_id,
        workspace_id=run.workspace_id,
        source_type=DatasetSourceType.PDF_TABLE,
        source_version=reference.source_version,
        content_hash=reference.source_version,
        title=reference.title,
        columns=tuple(
            DatasetColumn(
                key=column.key,
                label=column.label,
                type=DatasetColumnType(column.type),
                unit=column.unit,
                source_index=index,
            )
            for index, column in enumerate(reference.columns)
        ),
        row_count=reference.row_count,
        locator=PdfTableLocator(
            document_id=reference.document_id,
            table_id=reference.table_id,
            page_start=reference.page_start,
            page_end=reference.page_end,
            extraction_method=reference.extraction_method,
        ),
        storage=MongoDatasetStorage(
            collection="structured_tables",
            record_id=reference.table_id,
        ),
    )


def _planning_source_handles(
    *,
    run: AnalysisRun,
    normalization: NormalizationResult,
    evidence: EvidencePackage,
    augmented: AugmentedEvidence | None,
) -> tuple[DatasetHandle, ...]:
    """Materialize row-free handles for PDF tables selected during Phase 7."""

    selected_ids = {
        source_id
        for dataset in normalization.datasets
        for source_id in dataset.source_dataset_ids
    }
    references = {item.dataset_id: item for item in evidence.datasets}
    if augmented is not None:
        references.update(
            {
                item.dataset.dataset_id: item.dataset
                for item in augmented.added_datasets
            }
        )
    handles: list[DatasetHandle] = []
    for dataset_id in sorted(selected_ids):
        reference = references.get(dataset_id)
        if (
            reference is None
            or reference.source_type != DatasetSourceType.PDF_TABLE.value
        ):
            continue
        handles.append(_pdf_dataset_handle(run=run, reference=reference))
    return tuple(handles)


class _MilestoneProjector:
    """Projects cumulative graph states into idempotent, bounded events."""

    def __init__(self, reporter: Phase7ProgressReporter) -> None:
        self._reporter = reporter
        self._emitted: set[str] = set()

    async def emit_started(
        self,
        *,
        document_count: int,
        pinned_dataset_count: int,
    ) -> None:
        payload = {
            "selected_document_count": document_count,
            "pinned_dataset_count": pinned_dataset_count,
        }
        await self._emit(
            event_type=AnalysisEventType.RETRIEVAL_STARTED,
            key="phase7:retrieval:started",
            payload=payload,
        )
        await self._emit(
            event_type=AnalysisEventType.REQUIREMENTS_STARTED,
            key="phase7:requirements:started",
            payload=payload,
        )

    async def project(self, state: Mapping[str, Any]) -> None:
        await self._retrieval(state.get("retrieval_result"))
        await self._requirements(state.get("analysis_requirements"))
        await self._hydration(state.get("evidence_package"))
        await self._profiles(state.get("dataset_profiles"))
        await self._assessment(state.get("evidence_assessment"))
        await self._completion(state.get("augmented_evidence"))
        await self._normalization(state.get("normalization_result"))

    async def _retrieval(self, value: object) -> None:
        if value is None:
            return
        artifact = _artifact(RetrievalResult, value)
        await self._emit(
            event_type=AnalysisEventType.RETRIEVAL_COMPLETED,
            key="phase7:retrieval:completed",
            payload={
                "retrieval_scope": artifact.retrieval_scope,
                "table_reference_count": len(artifact.table_references),
                "table_candidate_count": len(artifact.table_candidates),
                "text_evidence_count": len(artifact.text_evidence),
            },
        )

    async def _requirements(self, value: object) -> None:
        if value is None:
            return
        artifact = _artifact(AnalysisRequirements, value)
        await self._emit(
            event_type=AnalysisEventType.REQUIREMENTS_COMPLETED,
            key="phase7:requirements:completed",
            payload={
                "operation": artifact.operation.value,
                "requirement_count": len(artifact.requirements),
                "required_count": sum(
                    requirement.required
                    for requirement in artifact.requirements
                ),
            },
        )

    async def _hydration(self, value: object) -> None:
        if value is None:
            return
        artifact = _artifact(EvidencePackage, value)
        await self._emit(
            event_type=AnalysisEventType.EVIDENCE_HYDRATED,
            key="phase7:evidence:hydrated",
            payload={
                "status": artifact.status,
                "retrieved_table_count": artifact.retrieved_table_count,
                "hydrated_dataset_count": artifact.hydrated_table_count,
                "unresolved_table_count": len(artifact.unresolved_tables),
            },
        )

    async def _profiles(self, value: object) -> None:
        if value is None:
            return
        artifact = _artifact(DatasetProfiles, value)
        await self._emit(
            event_type=AnalysisEventType.DATASETS_PROFILED,
            key="phase7:datasets:profiled",
            payload={
                "status": artifact.status,
                "requested_count": artifact.requested_count,
                "profiled_count": artifact.profiled_count,
                "failure_count": len(artifact.failures),
            },
        )

    async def _assessment(self, value: object) -> None:
        if value is None:
            return
        artifact = _artifact(EvidenceAssessment, value)
        await self._emit(
            event_type=AnalysisEventType.EVIDENCE_ASSESSED,
            key="phase7:evidence:assessed",
            payload={
                "decision": artifact.decision.value,
                "required_count": artifact.required_count,
                "supported_count": artifact.supported_count,
                "partial_count": artifact.partial_count,
                "missing_count": artifact.missing_count,
                "conflicting_count": artifact.conflicting_count,
                "ambiguous_count": artifact.ambiguous_count,
                "ambiguity_llm_used": (
                    artifact.diagnostics.ambiguity_llm_used
                ),
            },
        )

    async def _completion(self, value: object) -> None:
        if value is None:
            return
        artifact = _artifact(AugmentedEvidence, value)
        await self._emit(
            event_type=AnalysisEventType.EVIDENCE_COMPLETED,
            key="phase7:evidence:completed",
            payload={
                "status": artifact.status.value,
                "final_decision": artifact.final_decision,
                "added_dataset_count": len(artifact.added_datasets),
                "fact_count": len(artifact.facts),
                "derived_dataset_count": len(artifact.derived_datasets),
                "remaining_requirement_count": len(
                    artifact.remaining_requirement_ids
                ),
            },
        )

    async def _normalization(self, value: object) -> None:
        if value is None:
            return
        artifact = _artifact(NormalizationResult, value)
        if not artifact.datasets:
            await self._emit(
                event_type=AnalysisEventType.DATASET_PREPARED,
                key="phase7:datasets:prepared:empty",
                phase=AnalysisRunPhase.NORMALIZATION,
                payload={
                    "prepared_dataset_count": 0,
                    "selected_fact_count": len(artifact.selected_fact_ids),
                    "selected_derived_dataset_count": len(
                        artifact.selected_derived_dataset_ids
                    ),
                    "non_tabular_requirement_count": len(
                        artifact.non_tabular_requirement_ids
                    ),
                },
            )
            return
        for dataset in artifact.datasets:
            await self._emit(
                event_type=AnalysisEventType.DATASET_PREPARED,
                key=(
                    "phase7:dataset:"
                    f"{_deduplication_suffix(dataset.normalized_dataset_id)}"
                ),
                phase=AnalysisRunPhase.NORMALIZATION,
                payload={
                    "dataset_id": dataset.normalized_dataset_id,
                    "source_dataset_ids": list(dataset.source_dataset_ids),
                    "materialization": dataset.materialization.value,
                    "output_row_count": dataset.output_row_count,
                    "output_column_count": dataset.output_column_count,
                },
            )

    async def _emit(
        self,
        *,
        event_type: AnalysisEventType,
        key: str,
        payload: dict[str, Any],
        phase: AnalysisRunPhase = AnalysisRunPhase.EVIDENCE_PREPARATION,
    ) -> None:
        if key in self._emitted:
            return
        await self._reporter.emit(
            Phase7Progress(
                event_type=event_type,
                phase=phase,
                payload=payload,
                deduplication_key=key,
            )
        )
        self._emitted.add(key)


class Phase7AnalysisAdapter:
    """Execute today's Phase 1-7 graph behind a durable run boundary.

    The adapter deliberately stops at normalized datasets. It never reports a
    plan-ready state and does not mutate workbooks.
    """

    def __init__(self, graph: StreamingAnalysisGraph | None = None) -> None:
        self._graph = graph

    def _selected_graph(self) -> StreamingAnalysisGraph:
        if self._graph is None:
            from scripts.data_analysis_agent.analysis.graph import (
                data_analysis_graph,
            )

            self._graph = data_analysis_graph
        return self._graph

    async def execute(
        self,
        run: AnalysisRun,
        dataset_handles: Sequence[DatasetHandle] = (),
        reporter: Phase7ProgressReporter | None = None,
        is_cancelled: CancellationCheck | None = None,
        *,
        datasets: Sequence[DatasetHandle] | None = None,
        cancellation_check: CancellationCheck | None = None,
    ) -> Phase7ExecutionResult:
        with privacy_scope(run.privacy_mode), capture_llm_usage() as usage:
            result = await self._execute(
                run,
                dataset_handles=dataset_handles,
                reporter=reporter,
                is_cancelled=is_cancelled,
                datasets=datasets,
                cancellation_check=cancellation_check,
            )
        by_stage = usage.snapshot()
        return result.model_copy(
            update={
                "token_usage": total_token_usage(by_stage),
                "token_usage_by_stage": by_stage,
            }
        )

    async def _execute(
        self,
        run: AnalysisRun,
        dataset_handles: Sequence[DatasetHandle] = (),
        reporter: Phase7ProgressReporter | None = None,
        is_cancelled: CancellationCheck | None = None,
        *,
        datasets: Sequence[DatasetHandle] | None = None,
        cancellation_check: CancellationCheck | None = None,
    ) -> Phase7ExecutionResult:
        if datasets is not None:
            if dataset_handles:
                raise Phase7InputError(
                    "provide dataset_handles or datasets, not both"
                )
            dataset_handles = datasets
        if cancellation_check is not None:
            if is_cancelled is not None:
                raise Phase7InputError(
                    "provide is_cancelled or cancellation_check, not both"
                )
            is_cancelled = cancellation_check
        pinned = tuple(dataset_handles)
        self._validate_inputs(run=run, datasets=pinned)
        selected_reporter = reporter or NullPhase7ProgressReporter()
        selected_cancellation = is_cancelled or _never_cancelled
        projector = _MilestoneProjector(selected_reporter)

        await self._raise_if_cancelled(selected_cancellation)
        await projector.emit_started(
            document_count=len(run.selected_document_ids),
            pinned_dataset_count=len(pinned),
        )

        state = create_analysis_state(
            user_id=run.user_id,
            chat_id=run.chat_id,
            workspace_id=run.workspace_id,
            # A follow-up question comes with the earlier ones that it follows (P23).
            query=run.question_in_full(),
            document_ids=run.selected_document_ids,
            pinned_datasets=pinned,
            privacy_mode=run.privacy_mode,
            run_id=run.run_id,
        )
        final_state: Mapping[str, Any] | None = None
        iterator = aiter(
            self._selected_graph().astream(
                state,
                config=analysis_thread_config(state),
                stream_mode="values",
            )
        )
        while True:
            await self._raise_if_cancelled(selected_cancellation)
            try:
                update = await anext(iterator)
            except StopAsyncIteration:
                break
            except Exception:
                return self._failed_result(
                    final_state=final_state,
                    code="phase7_graph_execution_failed",
                    retryable=True,
                )
            await self._raise_if_cancelled(selected_cancellation)
            if not isinstance(update, Mapping):
                return self._failed_result(
                    final_state=final_state,
                    code="phase7_invalid_graph_update",
                    retryable=False,
                )
            final_state = update
            try:
                await projector.project(update)
            except ValidationError:
                return self._failed_result(
                    final_state=final_state,
                    code="phase7_invalid_graph_state",
                    retryable=False,
                )

        await self._raise_if_cancelled(selected_cancellation)
        result = self._map_result(final_state, run=run)
        if result.outcome != AnalysisRunOutcome.DATASETS_PREPARED:
            return result
        return result.model_copy(
            update={"warnings": (*_sheet_notes(pinned), *result.warnings)[:100]}
        )

    @staticmethod
    def _validate_inputs(
        *,
        run: AnalysisRun,
        datasets: tuple[DatasetHandle, ...],
    ) -> None:
        identities = tuple(
            (dataset.dataset_id, dataset.source_version)
            for dataset in datasets
        )
        if len(identities) != len(set(identities)):
            raise Phase7InputError("pinned dataset versions must be unique")
        if len({dataset_id for dataset_id, _ in identities}) != len(identities):
            raise Phase7InputError(
                "one immutable version per pinned dataset is required"
            )
        for dataset in datasets:
            if dataset.user_id != run.user_id:
                raise Phase7InputError(
                    "pinned datasets must belong to the run user"
                )
            if dataset.workspace_id != run.workspace_id:
                raise Phase7InputError(
                    "pinned datasets must belong to the run workspace"
                )

        expected = {
            (reference.dataset_id, reference.source_version)
            for reference in run.input_dataset_versions
        }
        if expected != set(identities):
            raise Phase7InputError(
                "pinned datasets do not match the run's immutable versions"
            )
        if not run.selected_document_ids and not datasets:
            raise Phase7InputError("the run has no analysis source")

    @staticmethod
    async def _raise_if_cancelled(
        cancellation_check: CancellationCheck,
    ) -> None:
        if await cancellation_check():
            raise Phase7ExecutionCancelled(
                "analysis cancellation was requested"
            )

    def _map_result(
        self,
        final_state: Mapping[str, Any] | None,
        *,
        run: AnalysisRun,
    ) -> Phase7ExecutionResult:
        if final_state is None:
            return self._failed_result(
                final_state=None,
                code="phase7_empty_graph_result",
                retryable=True,
            )
        try:
            graph_phase = _phase(final_state.get("phase"))
        except (TypeError, ValueError):
            return self._failed_result(
                final_state=final_state,
                code="phase7_invalid_final_phase",
                retryable=False,
            )

        warnings = _issue_summaries(final_state.get("warnings"))
        errors = _issue_summaries(final_state.get("errors"))
        if graph_phase == AnalysisPhase.PREPARED:
            try:
                artifact = _artifact(
                    NormalizationResult,
                    final_state.get("normalization_result")
                )
                requirements = _artifact(
                    AnalysisRequirements,
                    final_state.get("analysis_requirements"),
                )
                profiles = _artifact(
                    DatasetProfiles,
                    final_state.get("dataset_profiles"),
                )
                evidence = _artifact(
                    EvidencePackage,
                    final_state.get("evidence_package"),
                )
                augmented_value = final_state.get("augmented_evidence")
                augmented = (
                    _artifact(AugmentedEvidence, augmented_value)
                    if augmented_value is not None
                    else None
                )
            except ValidationError:
                return self._failed_result(
                    final_state=final_state,
                    code="phase7_invalid_normalization_result",
                    retryable=False,
                )
            if not artifact.can_analyze:
                return self._failed_result(
                    final_state=final_state,
                    code="phase7_normalization_incomplete",
                    retryable=False,
                )
            return Phase7ExecutionResult(
                outcome=AnalysisRunOutcome.DATASETS_PREPARED,
                graph_phase=graph_phase,
                final_dataset_ids=tuple(
                    dataset.normalized_dataset_id
                    for dataset in artifact.datasets
                ),
                source_dataset_ids=tuple(
                    dict.fromkeys(
                        source_id
                        for dataset in artifact.datasets
                        for source_id in dataset.source_dataset_ids
                    )
                ),
                selected_fact_ids=artifact.selected_fact_ids,
                selected_derived_dataset_ids=(
                    artifact.selected_derived_dataset_ids
                ),
                prepared_dataset_count=artifact.prepared_dataset_count,
                total_input_rows=artifact.total_input_rows,
                total_output_rows=artifact.total_output_rows,
                warnings=warnings,
                errors=errors,
                # The graph already validates these checkpoint artifacts at
                # their producing nodes. Avoid recursively rebuilding large
                # immutable profile models on the worker boundary.
                planning_artifacts=Phase7PlanningArtifacts.model_construct(
                    requirements=requirements,
                    dataset_profiles=profiles,
                    normalization=artifact,
                    source_dataset_handles=_planning_source_handles(
                        run=run,
                        normalization=artifact,
                        evidence=evidence,
                        augmented=augmented,
                    ),
                ),
            )

        if graph_phase == AnalysisPhase.FAILED:
            return self._failed_result(
                final_state=final_state,
                code="phase7_pipeline_failed",
                retryable=any(item.retryable for item in errors),
            )

        assessment_value = final_state.get("evidence_assessment")
        if assessment_value is not None:
            try:
                decision = _artifact(
                    EvidenceAssessment,
                    assessment_value,
                ).decision
            except ValidationError:
                decision = None
            if decision in {
                ReadinessDecision.NEEDS_CLARIFICATION,
                ReadinessDecision.UNANSWERABLE,
            }:
                no_help_from_ai = tuple(
                    item
                    for item in warnings
                    if item.code in {AI_SERVICE_BUSY, AI_SERVICE_REFUSED}
                )
                if no_help_from_ai:
                    # What the question needs was only a guess, so it isn't the
                    # question that has to change.
                    return Phase7ExecutionResult(
                        outcome=AnalysisRunOutcome.FAILED,
                        graph_phase=graph_phase,
                        warnings=warnings,
                        errors=no_help_from_ai[:1],
                    )
                return Phase7ExecutionResult(
                    outcome=(
                        AnalysisRunOutcome.UNANSWERABLE
                        if decision == ReadinessDecision.UNANSWERABLE
                        else AnalysisRunOutcome.CLARIFICATION_REQUIRED
                    ),
                    graph_phase=graph_phase,
                    warnings=(_what_is_missing(final_state), *warnings)[:100],
                    errors=errors,
                )
        return self._failed_result(
            final_state=final_state,
            code="phase7_incomplete_graph_result",
            message="I couldn't find an answer to this in your document or sheet.",
            retryable=False,
        )

    @staticmethod
    def _failed_result(
        *,
        final_state: Mapping[str, Any] | None,
        code: str,
        retryable: bool,
        message: str = _COULD_NOT_READ,
    ) -> Phase7ExecutionResult:
        try:
            graph_phase = (
                _phase(final_state.get("phase"))
                if final_state is not None
                else AnalysisPhase.FAILED
            )
        except (TypeError, ValueError):
            graph_phase = AnalysisPhase.FAILED
        warnings = _issue_summaries(
            final_state.get("warnings") if final_state is not None else None
        )
        # The user reads these on the page, so they are in plain words. The codes and
        # the log still say what exactly failed.
        errors = [
            error
            if error.code in {AI_SERVICE_BUSY, AI_SERVICE_REFUSED}
            else error.model_copy(update={"message": _COULD_NOT_READ})
            for error in _issue_summaries(
                final_state.get("errors") if final_state is not None else None
            )
        ]
        if not errors:
            errors.append(
                _system_error(
                    code=code,
                    message=message,
                    retryable=retryable,
                )
            )
        return Phase7ExecutionResult(
            outcome=AnalysisRunOutcome.FAILED,
            graph_phase=graph_phase,
            warnings=warnings,
            errors=tuple(errors),
        )


__all__ = ["Phase7AnalysisAdapter"]
