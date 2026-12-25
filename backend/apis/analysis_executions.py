"""Tenant-scoped reads of what a run actually executed (Phase 9.14.1).

    GET .../execution           what ran, how much it moved, and how it ended
    GET .../execution/preview   the bounded result sample
    GET .../execution/chart     the chart under it, from the full result
    GET .../execution/rows      some rows of the full result, from any row on
    GET .../execution/download  the full result as an Excel or a CSV file

The split is deliberate. The first route answers from MongoDB alone, so a client
watching a run can poll it without touching blob storage. Only the others spend
a download, and only on a result that has actually published. The chart has a route
of its own, so that a problem with it can never cost the table. The last two are only
used when the user asks for more than the sample (P23 in docs/known-problems.md).

Nothing here exposes how an execution is addressed internally. The execution key
is a deterministic content hash used for idempotency and cache lookup; the
recipe hash and input signatures are what it is derived from. A client addresses
a run, so those stay server-side — the same boundary `AnalysisRunView` already
draws when it withholds `current_execution_id` from the run view.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Protocol, cast
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from pydantic import BaseModel, ConfigDict

from apis.analysis_plans import AnalysisPlanAPIService, get_analysis_planning_service
from apis.analysis_runs import (
    AnalysisRunAPIService,
    AnalysisRunView,
    get_analysis_run_service,
)
from apis.deps import current_user_id, verify_internal_secret
from scripts.data_analysis_agent.runtime.execution.results.charts import (
    ChartAnswer,
    ResultChart,
    question_about_the_chart,
)
from scripts.data_analysis_agent.runtime.execution.results.full_result import (
    CONTENT_TYPES,
    MAX_PAGE_ROWS,
    FileKind,
    ResultRowsPage,
    ResultTooBigError,
)
from scripts.data_analysis_agent.runtime.execution.results.previews import (
    ResultPreview,
)
from scripts.data_analysis_agent.runtime.execution.results.reader import (
    ResultUnavailableError,
)
from scripts.data_analysis_agent.runtime.models.executions import (
    AnalysisExecution,
    ExecutionMetrics,
    ExecutionStatus,
    StageStatus,
)
from scripts.data_analysis_agent.runtime.models.plans import AnalysisPlan, PlanColumn
from scripts.data_analysis_agent.runtime.models.runs import AnalysisRunStatus
from scripts.data_analysis_agent.runtime.repositories.executions import (
    ExecutionNotFoundError,
    ExecutionRepositoryError,
)
from scripts.data_analysis_agent.runtime.repositories.plans import (
    AnalysisPlanRepositoryError,
)
from scripts.data_analysis_agent.runtime.repositories.runs import (
    AnalysisRunNotFoundError,
    AnalysisRunStoreError,
)
from scripts.data_analysis_agent.runtime.services.execution_reader import (
    ExecutionReadService,
)


router = APIRouter(prefix="/analysis/runs", tags=["analysis-executions"])

TraceId = Annotated[
    str | None,
    Header(
        alias="X-Request-ID",
        max_length=200,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$",
    ),
]


class AnalysisExecutionAPIService(Protocol):
    """Composition boundary implemented by the durable read service."""

    async def get_for_run(
        self,
        *,
        user_id: str,
        run_id: str,
        execution_id: str | None = None,
    ) -> AnalysisExecution: ...

    async def read_preview(
        self,
        *,
        user_id: str,
        run_id: str,
        execution_id: str | None = None,
    ) -> tuple[AnalysisExecution, ResultPreview]: ...

    async def read_chart(
        self,
        *,
        user_id: str,
        run_id: str,
        execution_id: str | None = None,
        plan: AnalysisPlan | None,
        question: str,
        mixed_units: bool = False,
    ) -> tuple[AnalysisExecution, ChartAnswer]: ...

    async def read_rows(
        self,
        *,
        user_id: str,
        run_id: str,
        execution_id: str | None = None,
        offset: int = 0,
        limit: int = MAX_PAGE_ROWS,
    ) -> tuple[AnalysisExecution, ResultRowsPage]: ...

    async def read_file(
        self,
        *,
        user_id: str,
        run_id: str,
        execution_id: str | None = None,
        kind: FileKind,
    ) -> tuple[AnalysisExecution, bytes]: ...


def get_analysis_execution_service(request: Request) -> AnalysisExecutionAPIService:
    service = getattr(request.app.state, "analysis_execution_reader", None)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Analysis execution history is unavailable",
        )
    return cast(ExecutionReadService, service)


class ExecutionStageView(BaseModel):
    """One logical stage, without the checkpoint that lets a worker resume it."""

    stage_id: str
    step_ids: tuple[str, ...]
    status: StageStatus
    input_rows: int
    output_rows: int
    output_columns: int
    duration_ms: float

    model_config = ConfigDict(extra="forbid", frozen=True)


class ExecutionView(BaseModel):
    """Tenant-safe execution record; idempotency internals stay private."""

    execution_id: str
    run_id: str
    plan_id: str
    plan_hash: str
    status: ExecutionStatus
    engine_version: str
    semantics_version: str
    current_stage_id: str | None
    stages: tuple[ExecutionStageView, ...]
    #: True once a result bundle is published and readable.
    has_result: bool
    result_content_hash: str | None
    result_columns: tuple[PlanColumn, ...]
    metrics: ExecutionMetrics
    failure_code: str | None
    failure_message: str | None
    warnings: tuple[str, ...]
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    updated_at: datetime

    model_config = ConfigDict(extra="forbid", frozen=True)

    @classmethod
    def from_execution(cls, execution: AnalysisExecution) -> "ExecutionView":
        return cls(
            execution_id=execution.execution_id,
            run_id=execution.run_id,
            plan_id=execution.plan_id,
            plan_hash=execution.plan_hash,
            status=execution.status,
            engine_version=execution.engine_version,
            semantics_version=execution.semantics_version,
            current_stage_id=execution.current_stage_id,
            stages=tuple(
                ExecutionStageView(
                    stage_id=stage.stage_id,
                    step_ids=stage.step_ids,
                    status=stage.status,
                    input_rows=stage.input_rows,
                    output_rows=stage.output_rows,
                    output_columns=stage.output_columns,
                    duration_ms=stage.duration_ms,
                )
                for stage in execution.stages
            ),
            has_result=execution.artifacts is not None,
            result_content_hash=execution.result_content_hash,
            result_columns=execution.result_columns,
            metrics=execution.metrics,
            failure_code=execution.failure_code,
            failure_message=execution.failure_message,
            warnings=execution.warnings,
            created_at=execution.created_at,
            started_at=execution.started_at,
            finished_at=execution.finished_at,
            updated_at=execution.updated_at,
        )


class ExecutionResponse(BaseModel):
    execution: ExecutionView
    run: AnalysisRunView

    model_config = ConfigDict(extra="forbid", frozen=True)


class ExecutionPreviewResponse(BaseModel):
    """The sample, bound to the exact result it was taken from."""

    execution_id: str
    #: The result's content hash, so a client can tell which result this
    #: samples — two runs of the same recipe produce the same digest.
    content_hash: str | None
    preview: ResultPreview

    model_config = ConfigDict(extra="forbid", frozen=True)


class ExecutionChartResponse(BaseModel):
    """The chart under the result table, bound to the result it was drawn from."""

    execution_id: str
    content_hash: str | None
    #: None if this answer has no chart.
    chart: ResultChart | None
    #: Why not, if the user should hear it: "Pie charts aren't available yet."
    reason: str | None

    model_config = ConfigDict(extra="forbid", frozen=True)


class ExecutionRowsResponse(BaseModel):
    """Some rows of the full result, bound to the result they were read from."""

    execution_id: str
    #: The same hash as the sample's, so the page can tell that both show one result.
    content_hash: str | None
    page: ResultRowsPage

    model_config = ConfigDict(extra="forbid", frozen=True)


def _execution_error(error: Exception) -> None:
    if isinstance(error, (ExecutionNotFoundError, AnalysisRunNotFoundError)):
        raise HTTPException(
            status_code=404,
            detail="Analysis execution not found",
        ) from error
    if isinstance(error, ResultTooBigError):
        # Written for the user: it says which file to take instead.
        raise HTTPException(status_code=413, detail=str(error)) from error
    if isinstance(error, ResultUnavailableError):
        # The execution is real and readable; it just has no published result
        # to sample yet. That is a state conflict, not a missing resource.
        raise HTTPException(status_code=409, detail=str(error)) from error
    if isinstance(error, (ExecutionRepositoryError, AnalysisRunStoreError)):
        raise HTTPException(
            status_code=503,
            detail="Analysis execution history is temporarily unavailable",
        ) from error
    raise error


async def _authorized_run(
    *,
    run_id: UUID,
    user_id: str,
    runs: AnalysisRunAPIService,
):
    """Resolve the run first, so a cross-tenant read is a 404 either way."""

    run = await runs.get_run(user_id=user_id, run_id=str(run_id))
    if run is None:
        raise AnalysisRunNotFoundError("analysis run not found")
    return run


@router.get("/{run_id}/execution", response_model=ExecutionResponse)
async def get_run_execution(
    run_id: UUID,
    response: Response,
    trace_id: TraceId = None,
    user_id: str = Depends(current_user_id),
    _: None = Depends(verify_internal_secret),
    runs: AnalysisRunAPIService = Depends(get_analysis_run_service),
    executions: AnalysisExecutionAPIService = Depends(
        get_analysis_execution_service
    ),
) -> ExecutionResponse:
    """Return what this run executed, without touching blob storage."""

    response.headers["Cache-Control"] = "no-store"
    if trace_id:
        response.headers["X-Request-ID"] = trace_id
    try:
        run = await _authorized_run(run_id=run_id, user_id=user_id, runs=runs)
        execution = await executions.get_for_run(
            user_id=user_id,
            run_id=str(run_id),
            execution_id=run.current_execution_id,
        )
    except Exception as error:  # narrowed by _execution_error
        _execution_error(error)
        raise  # pragma: no cover - _execution_error always raises
    return ExecutionResponse(
        execution=ExecutionView.from_execution(execution),
        run=AnalysisRunView.from_run(run),
    )


@router.get(
    "/{run_id}/execution/preview",
    response_model=ExecutionPreviewResponse,
)
async def get_run_execution_preview(
    run_id: UUID,
    response: Response,
    trace_id: TraceId = None,
    user_id: str = Depends(current_user_id),
    _: None = Depends(verify_internal_secret),
    runs: AnalysisRunAPIService = Depends(get_analysis_run_service),
    executions: AnalysisExecutionAPIService = Depends(
        get_analysis_execution_service
    ),
) -> ExecutionPreviewResponse:
    """Return the bounded sample this run's result published."""

    response.headers["Cache-Control"] = "no-store"
    if trace_id:
        response.headers["X-Request-ID"] = trace_id
    try:
        run = await _authorized_run(run_id=run_id, user_id=user_id, runs=runs)
        execution, preview = await executions.read_preview(
            user_id=user_id,
            run_id=str(run_id),
            execution_id=run.current_execution_id,
        )
    except Exception as error:  # narrowed by _execution_error
        _execution_error(error)
        raise  # pragma: no cover - _execution_error always raises
    return ExecutionPreviewResponse(
        execution_id=execution.execution_id,
        content_hash=execution.result_content_hash,
        preview=preview,
    )


@router.get(
    "/{run_id}/execution/chart",
    response_model=ExecutionChartResponse,
)
async def get_run_execution_chart(
    run_id: UUID,
    response: Response,
    trace_id: TraceId = None,
    user_id: str = Depends(current_user_id),
    _: None = Depends(verify_internal_secret),
    runs: AnalysisRunAPIService = Depends(get_analysis_run_service),
    planning: AnalysisPlanAPIService = Depends(get_analysis_planning_service),
    executions: AnalysisExecutionAPIService = Depends(
        get_analysis_execution_service
    ),
) -> ExecutionChartResponse:
    """Return the chart that this run's own plan chose, with all of its points."""

    response.headers["Cache-Control"] = "no-store"
    if trace_id:
        response.headers["X-Request-ID"] = trace_id
    try:
        run = await _authorized_run(run_id=run_id, user_id=user_id, runs=runs)
        plan = None
        # The run's notes say if a column mixes currencies, and they are only complete
        # once the run has finished. A result can be there a moment earlier. Until
        # then there is no chart, rather than one that has to be taken back.
        if run.status is AnalysisRunStatus.SUCCEEDED:
            try:
                plan = await planning.get_current_plan(
                    user_id=user_id,
                    run_id=str(run_id),
                )
            except AnalysisPlanRepositoryError:
                # Without its plan, an answer only has no chart.
                plan = None
        execution, answer = await executions.read_chart(
            user_id=user_id,
            run_id=str(run_id),
            execution_id=run.current_execution_id,
            plan=plan,
            # For a follow-up question, an earlier one can have asked for the chart.
            question=question_about_the_chart(run.prompt, run.earlier_prompts),
            # "€200" and "$100" count as 200 and 100. The sentence is left out
            # then as well.
            mixed_units=any(
                note.code == "mixed_units" for note in run.warnings_summary
            ),
        )
    except Exception as error:  # narrowed by _execution_error
        _execution_error(error)
        raise  # pragma: no cover - _execution_error always raises
    return ExecutionChartResponse(
        execution_id=execution.execution_id,
        content_hash=execution.result_content_hash,
        chart=answer.chart,
        reason=answer.reason,
    )


@router.get(
    "/{run_id}/execution/rows",
    response_model=ExecutionRowsResponse,
)
async def get_run_execution_rows(
    run_id: UUID,
    response: Response,
    offset: int = Query(default=0, ge=0, le=10_000_000),
    limit: int = Query(default=MAX_PAGE_ROWS, ge=1, le=MAX_PAGE_ROWS),
    trace_id: TraceId = None,
    user_id: str = Depends(current_user_id),
    _: None = Depends(verify_internal_secret),
    runs: AnalysisRunAPIService = Depends(get_analysis_run_service),
    executions: AnalysisExecutionAPIService = Depends(
        get_analysis_execution_service
    ),
) -> ExecutionRowsResponse:
    """Return rows of this run's full result, for the table that the user opens."""

    response.headers["Cache-Control"] = "no-store"
    if trace_id:
        response.headers["X-Request-ID"] = trace_id
    try:
        run = await _authorized_run(run_id=run_id, user_id=user_id, runs=runs)
        execution, page = await executions.read_rows(
            user_id=user_id,
            run_id=str(run_id),
            execution_id=run.current_execution_id,
            offset=offset,
            limit=limit,
        )
    except Exception as error:  # narrowed by _execution_error
        _execution_error(error)
        raise  # pragma: no cover - _execution_error always raises
    return ExecutionRowsResponse(
        execution_id=execution.execution_id,
        content_hash=execution.result_content_hash,
        page=page,
    )


@router.get(
    "/{run_id}/execution/download",
    responses={200: {"content": {value: {} for value in CONTENT_TYPES.values()}}},
    response_class=Response,
)
async def download_run_execution_result(
    run_id: UUID,
    kind: FileKind = Query(default="xlsx", alias="format"),
    trace_id: TraceId = None,
    user_id: str = Depends(current_user_id),
    _: None = Depends(verify_internal_secret),
    runs: AnalysisRunAPIService = Depends(get_analysis_run_service),
    executions: AnalysisExecutionAPIService = Depends(
        get_analysis_execution_service
    ),
) -> Response:
    """Return this run's full result as a file: every row, under its column names."""

    try:
        run = await _authorized_run(run_id=run_id, user_id=user_id, runs=runs)
        _execution, content = await executions.read_file(
            user_id=user_id,
            run_id=str(run_id),
            execution_id=run.current_execution_id,
            kind=kind,
        )
    except Exception as error:  # narrowed by _execution_error
        _execution_error(error)
        raise  # pragma: no cover - _execution_error always raises
    headers = {
        # The page names the file after the question. This name is for a download
        # that doesn't come from the page, and it holds nothing of the user's.
        "Content-Disposition": f'attachment; filename="result.{kind}"',
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if trace_id:
        headers["X-Request-ID"] = trace_id
    return Response(
        content=content,
        media_type=CONTENT_TYPES[kind],
        headers=headers,
    )


__all__ = [
    "AnalysisExecutionAPIService",
    "ExecutionChartResponse",
    "ExecutionPreviewResponse",
    "ExecutionResponse",
    "ExecutionRowsResponse",
    "ExecutionStageView",
    "ExecutionView",
    "get_analysis_execution_service",
    "router",
]
