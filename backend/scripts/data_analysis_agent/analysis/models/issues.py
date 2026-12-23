from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict

from scripts.data_analysis_agent.ai_service import (
    AI_SERVICE_BUSY,
    AI_SERVICE_REFUSED,
    AIServiceError,
)


class IssueSeverity(str, Enum):
    WARNING = "warning"
    ERROR = "error"


class IssueStage(str, Enum):
    RETRIEVAL = "retrieval"
    HYDRATION = "hydration"
    PROFILING = "profiling"
    REQUIREMENTS = "requirements"
    ASSESSMENT = "assessment"
    COMPLETION = "completion"
    PREPARATION = "preparation"


class IssueCode(str, Enum):
    RETRIEVAL_FAILED = "retrieval_failed"
    HYDRATION_FAILED = "hydration_failed"
    TABLE_NOT_AVAILABLE = "table_not_available"
    INVALID_TABLE = "invalid_table"
    STALE_RETRIEVAL_METADATA = "stale_retrieval_metadata"
    EMPTY_TABLE = "empty_table"
    DOCUMENT_METADATA_NOT_FOUND = "document_metadata_not_found"
    DOCUMENT_NOT_READY = "document_not_ready"
    PROFILE_CACHE_READ_FAILED = "profile_cache_read_failed"
    PROFILE_CACHE_WRITE_FAILED = "profile_cache_write_failed"
    PROFILE_DATA_LOAD_FAILED = "profile_data_load_failed"
    DATASET_NOT_AVAILABLE = "dataset_not_available"
    DATASET_VERSION_MISMATCH = "dataset_version_mismatch"
    DATASET_PROFILE_FAILED = "dataset_profile_failed"
    REQUIREMENTS_CACHE_READ_FAILED = "requirements_cache_read_failed"
    REQUIREMENTS_CACHE_WRITE_FAILED = "requirements_cache_write_failed"
    REQUIREMENTS_EXTRACTION_FALLBACK = "requirements_extraction_fallback"
    ASSESSMENT_METADATA_LOAD_FAILED = "assessment_metadata_load_failed"
    ASSESSMENT_CACHE_READ_FAILED = "assessment_cache_read_failed"
    ASSESSMENT_CACHE_WRITE_FAILED = "assessment_cache_write_failed"
    AMBIGUITY_RESOLUTION_FAILED = "ambiguity_resolution_failed"
    CANDIDATE_RESCUE_FAILED = "candidate_rescue_failed"
    TEXT_EXTRACTION_FAILED = "text_extraction_failed"
    TEXT_EXTRACTION_CACHE_READ_FAILED = "text_extraction_cache_read_failed"
    TEXT_EXTRACTION_CACHE_WRITE_FAILED = "text_extraction_cache_write_failed"
    DERIVED_DATASET_WRITE_FAILED = "derived_dataset_write_failed"
    TARGETED_RETRIEVAL_FAILED = "targeted_retrieval_failed"
    EVIDENCE_COMPLETION_EXHAUSTED = "evidence_completion_exhausted"
    PREPARATION_DATA_LOAD_FAILED = "preparation_data_load_failed"
    PREPARATION_CACHE_READ_FAILED = "preparation_cache_read_failed"
    PREPARATION_CACHE_WRITE_FAILED = "preparation_cache_write_failed"
    DATASET_PREPARATION_FAILED = "dataset_preparation_failed"
    PREPARATION_VERSION_MISMATCH = "preparation_version_mismatch"
    PREPARATION_VALIDATION_FAILED = "preparation_validation_failed"
    # The page shows these to the user, so keep their messages plain.
    IDENTICAL_ROWS = "identical_rows"
    SHEET_TABLE_LEFT_OUT = "sheet_table_left_out"
    AI_SERVICE_BUSY = AI_SERVICE_BUSY
    AI_SERVICE_REFUSED = AI_SERVICE_REFUSED


class AnalysisIssue(BaseModel):
    """Machine-readable problem produced by a current analysis stage."""

    code: IssueCode
    severity: IssueSeverity
    stage: IssueStage
    message: str
    retryable: bool = False
    dataset_id: str | None = None
    table_id: str | None = None
    document_id: str | None = None

    model_config = ConfigDict(frozen=True, extra="forbid")


def ai_service_issues(
    error: BaseException | None,
    stage: IssueStage,
) -> tuple[AnalysisIssue, ...]:
    """Return what to tell the user if the AI service caused this error."""

    while error is not None and not isinstance(error, AIServiceError):
        error = error.__cause__
    if error is None:
        return ()
    return (
        AnalysisIssue(
            code=error.code,
            severity=IssueSeverity.WARNING,
            stage=stage,
            message=str(error),
            retryable=error.retryable,
        ),
    )
