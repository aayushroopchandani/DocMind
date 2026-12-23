from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Mapping

from ...models import (
    AnalysisIssue,
    AnalysisRequest,
    DatasetProfiles,
    EvidenceFact,
    EvidencePackage,
    IssueCode,
    IssueSeverity,
    IssueStage,
    RetrievalResult,
    SemanticRole,
    ai_service_issues,
)
from ...models.assessment import (
    AMBIGUITY_PROMPT_VERSION,
    EVIDENCE_ASSESSOR_VERSION,
    AssessmentDiagnostics,
    CoverageStatus,
    DocumentCoverage,
    EvidenceAssessment,
    EvidenceKind,
    MatchMethod,
    ReadinessDecision,
    RequirementCombinationCoverage,
    RequirementCoverage,
    assessment_cache_key,
)
from ...models.requirements import (
    AnalysisOperation,
    AnalysisRequirements,
    RequirementKind,
)
from ...repositories.assessment_cache import (
    AssessmentCache,
    AssessmentCacheError,
)
from ...repositories.assessment_metadata import (
    AssessmentMetadataRepository,
    AssessmentMetadataRepositoryError,
    TableAssessmentMetadata,
)
from ..sources import open_sheet_is_the_source
from .matcher import AmbiguityCandidate, DeterministicEvidenceMatcher
from .resolver import AmbiguityDecision, AmbiguityResolver
from .rules import contains_phrase, lexical_score, normalized_phrase


from scripts.data_analysis_agent.runtime.observability.logging import (
    get_analysis_logger,
)


logger = get_analysis_logger(__name__)


@dataclass(frozen=True, slots=True)
class AssessmentRunOutcome:
    artifact: EvidenceAssessment
    warnings: tuple[AnalysisIssue, ...] = ()


def _effective_document_scope(
    requirements: AnalysisRequirements,
    retrieval: RetrievalResult,
) -> AnalysisRequirements:
    """Require all named documents for explicit cross-entity comparisons."""

    cross_entity_comparison = (
        requirements.operation == AnalysisOperation.COMPARISON
        and len(requirements.selected_document_ids) > 1
        and len(retrieval.signals.entities) >= 2
    )
    if requirements.requires_all_selected_documents or not cross_entity_comparison:
        return requirements
    return requirements.model_copy(
        update={"requires_all_selected_documents": True}
    )


def _metadata_signatures(
    metadata: Mapping[str, TableAssessmentMetadata],
) -> tuple[tuple[str, str], ...]:
    output = []
    for table_id, item in metadata.items():
        digest = hashlib.sha256()
        digest.update(item.title.encode("utf-8"))
        digest.update(b"\x1f")
        digest.update(item.summary.encode("utf-8"))
        for keyword in item.keywords:
            digest.update(b"\x1e")
            digest.update(keyword.encode("utf-8"))
        output.append((table_id, digest.hexdigest()))
    return tuple(sorted(output))


def _apply_ambiguity_resolutions(
    *,
    requirements: AnalysisRequirements,
    coverage: tuple[RequirementCoverage, ...],
    candidates: tuple[AmbiguityCandidate, ...],
    resolutions: Mapping[str, object],
) -> tuple[tuple[RequirementCoverage, ...], int]:
    candidates_by_requirement: dict[str, list[AmbiguityCandidate]] = {}
    for candidate in candidates:
        candidates_by_requirement.setdefault(
            candidate.requirement.requirement_id,
            [],
        ).append(candidate)
    requirements_by_id = {
        item.requirement_id: item for item in requirements.requirements
    }
    output: list[RequirementCoverage] = []
    resolved_count = 0
    for item in coverage:
        item_candidates = candidates_by_requirement.get(item.requirement_id, [])
        if not item_candidates:
            output.append(item)
            continue
        matched = []
        explicit_no_match = 0
        ambiguous_left = 0
        for candidate in item_candidates:
            resolution = resolutions.get(candidate.pair_id)
            decision = getattr(resolution, "decision", None)
            confidence = float(getattr(resolution, "confidence", 0.0))
            if decision == AmbiguityDecision.MATCH and confidence >= 0.80:
                matched.append(
                    candidate.evidence.model_copy(
                        update={
                            "confidence": confidence,
                            "match_method": MatchMethod.LLM,
                        }
                    )
                )
                resolved_count += 1
            elif decision == AmbiguityDecision.NO_MATCH and confidence >= 0.70:
                explicit_no_match += 1
                resolved_count += 1
            else:
                ambiguous_left += 1

        requirement = requirements_by_id[item.requirement_id]
        required_documents = (
            set(requirements.selected_document_ids)
            if requirements.requires_all_selected_documents
            and not requirement.entity_names
            and requirement.kind
            in {
                RequirementKind.METRIC,
                RequirementKind.PERIOD,
                RequirementKind.DIMENSION,
                RequirementKind.UNIT,
            }
            else set()
        )
        matched_documents = {value.document_id for value in matched}
        missing_documents = required_documents - matched_documents
        if matched:
            combined_evidence = tuple(
                dict.fromkeys((*matched, *item.evidence))
            )[:12]
            output.append(
                RequirementCoverage(
                    requirement_id=item.requirement_id,
                    status=(
                        CoverageStatus.PARTIAL
                        if missing_documents
                        else CoverageStatus.SUPPORTED
                    ),
                    confidence=max(value.confidence for value in matched),
                    reason=(
                        "The ambiguity resolver confirmed a strict semantic match."
                        if not missing_documents
                        else (
                            "A semantic match was confirmed, but selected document "
                            "coverage remains incomplete."
                        )
                    ),
                    evidence=combined_evidence,
                    text_evidence_available=item.text_evidence_available,
                )
            )
        elif ambiguous_left:
            output.append(item)
        elif explicit_no_match and item.status == CoverageStatus.AMBIGUOUS:
            output.append(
                RequirementCoverage(
                    requirement_id=item.requirement_id,
                    status=CoverageStatus.MISSING,
                    confidence=0.0,
                    reason="Ambiguous candidates were rejected as non-equivalent.",
                    text_evidence_available=item.text_evidence_available,
                )
            )
        else:
            output.append(item)
    return tuple(output), resolved_count


def _evidence_identity(reference: object) -> tuple[str, str] | None:
    dataset_id = getattr(reference, "dataset_id", None)
    if dataset_id:
        return ("dataset", str(dataset_id))
    fact_id = getattr(reference, "fact_id", None)
    if fact_id:
        return ("fact", str(fact_id))
    return None


def _combination_document_ids(
    *,
    metric: object,
    metric_coverage: RequirementCoverage,
    requirements: AnalysisRequirements,
) -> tuple[str | None, ...]:
    if getattr(metric, "entity_names", ()):
        document_ids = tuple(
            dict.fromkeys(
                reference.document_id
                for reference in metric_coverage.evidence
                if _evidence_identity(reference) is not None
            )
        )
        return document_ids or (None,)
    if (
        requirements.requires_all_selected_documents
        or len(requirements.selected_document_ids) == 1
    ):
        return tuple(requirements.selected_document_ids)
    return (None,)


def _joint_requirement_coverage(
    *,
    requirements: AnalysisRequirements,
    coverage: tuple[RequirementCoverage, ...],
) -> tuple[
    tuple[RequirementCoverage, ...],
    tuple[RequirementCombinationCoverage, ...],
]:
    """Require metrics, periods and filters to share one dataset or fact."""

    required_items = tuple(
        item for item in requirements.requirements if item.required
    )
    metrics = tuple(
        item for item in required_items if item.kind == RequirementKind.METRIC
    )
    periods = tuple(
        item for item in required_items if item.kind == RequirementKind.PERIOD
    )
    constraints = tuple(
        item for item in required_items if item.kind == RequirementKind.FILTER
    )
    if not metrics or not periods:
        return coverage, ()

    coverage_by_id = {item.requirement_id: item for item in coverage}
    combinations: list[RequirementCombinationCoverage] = []
    incomplete_metric_ids: set[str] = set()
    for metric in metrics:
        metric_coverage = coverage_by_id.get(metric.requirement_id)
        if metric_coverage is None:
            continue
        for period in periods:
            period_coverage = coverage_by_id.get(period.requirement_id)
            if period_coverage is None:
                continue
            component_ids = (
                metric.requirement_id,
                period.requirement_id,
                *(item.requirement_id for item in constraints),
            )
            components = tuple(
                coverage_by_id[item_id]
                for item_id in component_ids
                if item_id in coverage_by_id
            )
            for document_id in _combination_document_ids(
                metric=metric,
                metric_coverage=metric_coverage,
                requirements=requirements,
            ):
                identities_by_component: list[set[tuple[str, str]]] = []
                references_by_identity: dict[
                    tuple[str, str],
                    list[object],
                ] = {}
                for component in components:
                    identities: set[tuple[str, str]] = set()
                    for reference in component.evidence:
                        if document_id and reference.document_id != document_id:
                            continue
                        identity = _evidence_identity(reference)
                        if identity is None:
                            continue
                        identities.add(identity)
                        references_by_identity.setdefault(identity, []).append(
                            reference
                        )
                    identities_by_component.append(identities)
                shared = (
                    set.intersection(*identities_by_component)
                    if identities_by_component
                    and all(identities_by_component)
                    else set()
                )
                shared_references = tuple(
                    sorted(
                        (
                            max(
                                references_by_identity[identity],
                                key=lambda item: item.confidence,
                            )
                            for identity in shared
                        ),
                        key=lambda item: (
                            -item.confidence,
                            item.document_id,
                            item.dataset_id or "",
                            item.fact_id or "",
                        ),
                    )[:12]
                )
                status = (
                    CoverageStatus.SUPPORTED
                    if shared_references
                    else CoverageStatus.MISSING
                )
                if status != CoverageStatus.SUPPORTED:
                    incomplete_metric_ids.add(metric.requirement_id)
                payload = "\x1f".join(
                    (
                        *component_ids,
                        document_id or "",
                    )
                )
                combination_id = (
                    "coverage_"
                    + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
                )
                combinations.append(
                    RequirementCombinationCoverage(
                        combination_id=combination_id,
                        requirement_ids=component_ids,
                        document_id=document_id,
                        status=status,
                        confidence=(
                            min(item.confidence for item in shared_references)
                            if shared_references
                            else 0.0
                        ),
                        reason=(
                            "One source jointly supports the metric, period and "
                            "required filters."
                            if shared_references
                            else (
                                "Requirements are individually supported, but no "
                                "single dataset or fact supports their combination."
                            )
                        ),
                        evidence=shared_references,
                    )
                )

    adjusted: list[RequirementCoverage] = []
    for item in coverage:
        if (
            item.requirement_id in incomplete_metric_ids
            and item.status == CoverageStatus.SUPPORTED
        ):
            adjusted.append(
                item.model_copy(
                    update={
                        "status": CoverageStatus.PARTIAL,
                        "reason": (
                            "Metric evidence exists, but at least one required "
                            "metric-period combination is unsupported."
                        ),
                    }
                )
            )
        else:
            adjusted.append(item)
    return tuple(adjusted), tuple(combinations)


def _document_coverage(
    *,
    requirements: AnalysisRequirements,
    evidence: EvidencePackage,
    profiles: DatasetProfiles,
    retrieval: RetrievalResult,
    facts: tuple[EvidenceFact, ...] = (),
) -> tuple[DocumentCoverage, ...]:
    profile_by_dataset = {
        profile.dataset_id: profile for profile in profiles.profiles
    }
    datasets_by_document: dict[str, list[str]] = {
        document_id: [] for document_id in requirements.selected_document_ids
    }
    names_by_document: dict[str, str] = {}
    for dataset in evidence.datasets:
        names_by_document[dataset.document_id] = dataset.document_name
        profile = profile_by_dataset.get(dataset.dataset_id)
        if profile is not None and profile.suitable_for_analysis:
            datasets_by_document.setdefault(dataset.document_id, []).append(
                dataset.dataset_id
            )
    chunks_by_document: dict[str, list[str]] = {
        document_id: [] for document_id in requirements.selected_document_ids
    }
    for chunk in retrieval.text_evidence:
        names_by_document.setdefault(chunk.document_id, chunk.document_name)
        chunks_by_document.setdefault(chunk.document_id, []).append(chunk.chunk_id)
    facts_by_document: dict[str, list[str]] = {
        document_id: [] for document_id in requirements.selected_document_ids
    }
    for fact in facts:
        facts_by_document.setdefault(fact.document_id, []).append(fact.fact_id)

    explicit_entities = {
        entity
        for item in requirements.requirements
        if item.required
        for entity in (
            (item.name,)
            if item.kind == RequirementKind.ENTITY
            else item.entity_names
        )
    }
    explicitly_required_documents: set[str] = set()
    for document_id in requirements.selected_document_ids:
        document_text = names_by_document.get(document_id, "")
        chunk_text = "\n".join(
            chunk.text
            for chunk in retrieval.text_evidence
            if chunk.document_id == document_id
        )
        if any(
            contains_phrase(f"{document_text}\n{chunk_text}", entity)
            or lexical_score(entity, document_text) >= 0.76
            for entity in explicit_entities
        ):
            explicitly_required_documents.add(document_id)

    require_every_document = (
        len(requirements.selected_document_ids) == 1
        or requirements.requires_all_selected_documents
    )
    output: list[DocumentCoverage] = []
    for document_id in requirements.selected_document_ids:
        dataset_ids = tuple(dict.fromkeys(datasets_by_document.get(document_id, [])))
        chunk_ids = tuple(dict.fromkeys(chunks_by_document.get(document_id, [])))
        fact_ids = tuple(dict.fromkeys(facts_by_document.get(document_id, [])))
        if requirements.table_evidence_required:
            status = (
                CoverageStatus.SUPPORTED
                if dataset_ids or fact_ids
                else CoverageStatus.PARTIAL
                if chunk_ids and requirements.text_evidence_acceptable
                else CoverageStatus.MISSING
            )
        else:
            status = (
                CoverageStatus.SUPPORTED
                if dataset_ids or chunk_ids or fact_ids
                else CoverageStatus.MISSING
            )
        output.append(
            DocumentCoverage(
                document_id=document_id,
                document_name=names_by_document.get(document_id, ""),
                required=(
                    require_every_document
                    or document_id in explicitly_required_documents
                ),
                status=status,
                dataset_ids=dataset_ids,
                text_chunk_ids=chunk_ids,
                fact_ids=fact_ids,
            )
        )
    return tuple(output)


def _join_is_supported(
    *,
    requirements: AnalysisRequirements,
    evidence: EvidencePackage,
    profiles: DatasetProfiles,
) -> bool:
    if not requirements.requires_join:
        return True
    selected_ids = {item.dataset_id for item in evidence.datasets}
    usable = [
        profile
        for profile in profiles.profiles
        if profile.dataset_id in selected_ids and profile.suitable_for_analysis
    ]
    if len(usable) < 2:
        return False
    label_sets = []
    has_time_axis = []
    for profile in usable:
        join_labels = {
            normalized_phrase(column.label)
            for column in profile.columns
            if column.semantic_role
            in {
                SemanticRole.DIMENSION,
                SemanticRole.CATEGORY,
                SemanticRole.IDENTIFIER,
                SemanticRole.TIME_PERIOD,
            }
            and normalized_phrase(column.label)
        }
        label_sets.append(join_labels)
        has_time_axis.append(
            any(
                column.semantic_role == SemanticRole.TIME_PERIOD
                for column in profile.columns
            )
            or profile.periods_in_headers
        )
    common_labels = set.intersection(*label_sets) if label_sets else set()
    return bool(common_labels) or all(has_time_axis)


def _readiness(
    *,
    requirements: AnalysisRequirements,
    coverage: tuple[RequirementCoverage, ...],
    document_coverage: tuple[DocumentCoverage, ...],
    evidence: EvidencePackage,
    profiles: DatasetProfiles,
    combination_coverage: tuple[RequirementCombinationCoverage, ...] = (),
) -> ReadinessDecision:
    if open_sheet_is_the_source(requirements, evidence, profiles):
        # The planner decides, because it sees the sheet's real columns.
        return ReadinessDecision.READY
    if not requirements.source_evidence_required:
        # Synthetic generation and schema/profile-only requests need a stable
        # workbook context, but their requested outputs must not be searched
        # for as if they were existing source values.
        profiled_ids = {item.dataset_id for item in profiles.profiles}
        if any(item.dataset_id in profiled_ids for item in evidence.datasets):
            return ReadinessDecision.READY
        return ReadinessDecision.NEEDS_CLARIFICATION
    if requirements.diagnostics.validation_conflicts:
        return ReadinessDecision.NEEDS_CLARIFICATION
    required_ids = {
        item.requirement_id
        for item in requirements.requirements
        if item.required
    }
    required_coverage = [
        item for item in coverage if item.requirement_id in required_ids
    ]
    if not required_coverage:
        required_documents_ready = all(
            item.status == CoverageStatus.SUPPORTED
            for item in document_coverage
            if item.required
        )
        has_supported_optional_evidence = any(
            item.status == CoverageStatus.SUPPORTED for item in coverage
        )
        if (
            required_documents_ready
            and (has_supported_optional_evidence or bool(document_coverage))
            and _join_is_supported(
                requirements=requirements,
                evidence=evidence,
                profiles=profiles,
            )
        ):
            return ReadinessDecision.READY
        return ReadinessDecision.NEEDS_CLARIFICATION
    if any(
        item.status in {CoverageStatus.CONFLICTING, CoverageStatus.AMBIGUOUS}
        for item in required_coverage
    ):
        return ReadinessDecision.NEEDS_CLARIFICATION
    incomplete_documents = [
        item
        for item in document_coverage
        if item.required and item.status != CoverageStatus.SUPPORTED
    ]
    incomplete = [
        item
        for item in required_coverage
        if item.status != CoverageStatus.SUPPORTED
    ]
    if any(
        item.status != CoverageStatus.SUPPORTED
        for item in combination_coverage
    ):
        incomplete = [
            *incomplete,
            *(
                item
                for item in coverage
                if item.requirement_id
                in {
                    requirement_id
                    for combination in combination_coverage
                    if combination.status != CoverageStatus.SUPPORTED
                    for requirement_id in combination.requirement_ids
                }
            ),
        ]
    if incomplete or incomplete_documents:
        if any(item.text_evidence_available for item in incomplete) or any(
            item.status == CoverageStatus.PARTIAL and item.text_chunk_ids
            for item in incomplete_documents
        ):
            return ReadinessDecision.NEEDS_TEXT_EXTRACTION
        if evidence.unresolved_tables or profiles.failures:
            return ReadinessDecision.NEEDS_CANDIDATE_RESCUE
        return ReadinessDecision.NEEDS_RETRIEVAL_REPAIR
    if not _join_is_supported(
        requirements=requirements,
        evidence=evidence,
        profiles=profiles,
    ):
        return ReadinessDecision.NEEDS_CLARIFICATION
    return ReadinessDecision.READY


def _build_artifact(
    *,
    requirements: AnalysisRequirements,
    evidence: EvidencePackage,
    profiles: DatasetProfiles,
    retrieval: RetrievalResult,
    coverage: tuple[RequirementCoverage, ...],
    ambiguity_model: str,
    deterministic_match_count: int,
    ambiguity_candidate_count: int,
    ambiguity_resolved_count: int,
    ambiguity_llm_used: bool,
    facts: tuple[EvidenceFact, ...] = (),
) -> EvidenceAssessment:
    coverage, combination_coverage = _joint_requirement_coverage(
        requirements=requirements,
        coverage=coverage,
    )
    document_coverage = _document_coverage(
        requirements=requirements,
        evidence=evidence,
        profiles=profiles,
        retrieval=retrieval,
        facts=facts,
    )
    decision = _readiness(
        requirements=requirements,
        coverage=coverage,
        document_coverage=document_coverage,
        evidence=evidence,
        profiles=profiles,
        combination_coverage=combination_coverage,
    )
    return EvidenceAssessment(
        ambiguity_model=ambiguity_model,
        decision=decision,
        coverage=coverage,
        combination_coverage=combination_coverage,
        document_coverage=document_coverage,
        required_count=sum(item.required for item in requirements.requirements),
        supported_count=sum(
            item.status == CoverageStatus.SUPPORTED for item in coverage
        ),
        partial_count=sum(item.status == CoverageStatus.PARTIAL for item in coverage),
        missing_count=sum(item.status == CoverageStatus.MISSING for item in coverage),
        conflicting_count=sum(
            item.status == CoverageStatus.CONFLICTING for item in coverage
        ),
        ambiguous_count=sum(
            item.status == CoverageStatus.AMBIGUOUS for item in coverage
        ),
        diagnostics=AssessmentDiagnostics(
            cache_hit=False,
            deterministic_match_count=deterministic_match_count,
            ambiguity_candidate_count=ambiguity_candidate_count,
            ambiguity_resolved_count=ambiguity_resolved_count,
            ambiguity_llm_used=ambiguity_llm_used,
        ),
    )


class EvidenceAssessmentRunner:
    """Assess readiness with deterministic rules and one selective LLM batch."""

    def __init__(
        self,
        *,
        metadata_repository: AssessmentMetadataRepository,
        cache: AssessmentCache,
        matcher: DeterministicEvidenceMatcher | None = None,
        resolver: AmbiguityResolver | None = None,
    ) -> None:
        self._metadata_repository = metadata_repository
        self._cache = cache
        self._matcher = matcher or DeterministicEvidenceMatcher()
        self._resolver = resolver or AmbiguityResolver()

    async def run(
        self,
        *,
        request: AnalysisRequest,
        requirements: AnalysisRequirements,
        retrieval: RetrievalResult,
        evidence: EvidencePackage,
        profiles: DatasetProfiles,
        facts: tuple[EvidenceFact, ...] = (),
    ) -> AssessmentRunOutcome:
        effective_requirements = _effective_document_scope(
            requirements,
            retrieval,
        )
        warnings: list[AnalysisIssue] = []
        metadata_load_failed = False
        try:
            pdf_datasets = tuple(
                item
                for item in evidence.datasets
                if item.source_type == "pdf_table"
            )
            metadata = (
                await self._metadata_repository.load_table_metadata(
                    user_id=request.user_id,
                    document_ids=request.document_ids,
                    table_ids=tuple(item.table_id for item in pdf_datasets),
                )
                if pdf_datasets
                else {}
            )
        except AssessmentMetadataRepositoryError:
            logger.exception("Assessment table metadata load failed")
            metadata = {}
            metadata_load_failed = True
            warnings.append(
                AnalysisIssue(
                    code=IssueCode.ASSESSMENT_METADATA_LOAD_FAILED,
                    severity=IssueSeverity.WARNING,
                    stage=IssueStage.ASSESSMENT,
                    message=(
                        "Compact table summaries could not be loaded; assessment "
                        "continued using dataset profiles."
                    ),
                    retryable=True,
                )
            )

        cache_key = assessment_cache_key(
            requirements=effective_requirements,
            evidence=evidence,
            profiles=profiles,
            retrieval=retrieval,
            ambiguity_model=self._resolver.model,
            metadata_signatures=_metadata_signatures(metadata),
            facts=facts,
        )
        try:
            cached = await self._cache.load(
                user_id=request.user_id,
                cache_key=cache_key,
            )
        except AssessmentCacheError:
            logger.exception("Evidence assessment cache read failed")
            cached = None
            warnings.append(
                AnalysisIssue(
                    code=IssueCode.ASSESSMENT_CACHE_READ_FAILED,
                    severity=IssueSeverity.WARNING,
                    stage=IssueStage.ASSESSMENT,
                    message="Cached evidence assessment could not be read.",
                    retryable=True,
                )
            )
        if cached is not None and (
            cached.assessor_version == EVIDENCE_ASSESSOR_VERSION
            and cached.ambiguity_prompt_version == AMBIGUITY_PROMPT_VERSION
            and cached.ambiguity_model == self._resolver.model
        ):
            diagnostics = cached.diagnostics.model_copy(update={"cache_hit": True})
            return AssessmentRunOutcome(
                artifact=cached.model_copy(update={"diagnostics": diagnostics}),
                warnings=tuple(warnings),
            )

        matched = self._matcher.match(
            requirements=effective_requirements,
            evidence=evidence,
            profiles=profiles,
            retrieval=retrieval,
            metadata=metadata,
            facts=facts,
        )
        # The planner settles these for an open sheet, so an extra AI call would
        # change nothing.
        ask_about_ambiguities = bool(
            matched.ambiguities
        ) and not open_sheet_is_the_source(
            effective_requirements,
            evidence,
            profiles,
        )
        resolutions = {}
        resolution_failed = False
        if ask_about_ambiguities:
            try:
                resolutions = await self._resolver.resolve(matched.ambiguities)
            except Exception as error:
                logger.exception("Evidence ambiguity resolution failed")
                resolution_failed = True
                warnings.extend(ai_service_issues(error, IssueStage.ASSESSMENT))
                warnings.append(
                    AnalysisIssue(
                        code=IssueCode.AMBIGUITY_RESOLUTION_FAILED,
                        severity=IssueSeverity.WARNING,
                        stage=IssueStage.ASSESSMENT,
                        message=(
                            "Ambiguous evidence could not be resolved; the "
                            "assessment remains conservative."
                        ),
                        retryable=True,
                    )
                )
        resolved_coverage, resolved_count = _apply_ambiguity_resolutions(
            requirements=effective_requirements,
            coverage=matched.coverage,
            candidates=matched.ambiguities,
            resolutions=resolutions,
        )
        artifact = _build_artifact(
            requirements=effective_requirements,
            evidence=evidence,
            profiles=profiles,
            retrieval=retrieval,
            coverage=resolved_coverage,
            ambiguity_model=self._resolver.model,
            deterministic_match_count=matched.deterministic_match_count,
            ambiguity_candidate_count=len(matched.ambiguities),
            ambiguity_resolved_count=resolved_count,
            ambiguity_llm_used=ask_about_ambiguities,
            facts=facts,
        )
        if not metadata_load_failed and not resolution_failed:
            try:
                await self._cache.save(
                    user_id=request.user_id,
                    cache_key=cache_key,
                    assessment=artifact,
                )
            except AssessmentCacheError:
                logger.exception("Evidence assessment cache write failed")
                warnings.append(
                    AnalysisIssue(
                        code=IssueCode.ASSESSMENT_CACHE_WRITE_FAILED,
                        severity=IssueSeverity.WARNING,
                        stage=IssueStage.ASSESSMENT,
                        message="Evidence assessment could not be cached.",
                        retryable=True,
                    )
                )
        return AssessmentRunOutcome(
            artifact=artifact,
            warnings=tuple(warnings),
        )
