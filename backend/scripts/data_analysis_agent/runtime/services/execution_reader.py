"""Reading a finished execution back for the client (Phase 9.14.1).

The write path addresses an execution by its deterministic key, because that is
what makes execution idempotent. A browser has no idea what that key is — it
holds a run — so this service is the read-side translation between the two.

Two rules shape it:

*Prefer the run's own pointer.* A run records `current_execution_id` when an
execution publishes. Following that pointer is exact. Falling back to "the newest
execution for this run" is only for records written before the pointer existed,
or for a run whose summary update was lost behind a completed execution.

*Never widen the tenant boundary.* Every lookup is filtered by `user_id` at the
repository, not merely checked afterwards, and an execution reached through a
pointer is still verified to belong to the run that named it. A stale or forged
pointer therefore reads as "not found" rather than as another tenant's result.

This service deliberately does not know about runs. The caller has already
resolved and authorized one — asking it to resolve a second time would be both
slower and a second place for the ownership rule to drift.
"""

from __future__ import annotations

import asyncio
import logging
import zlib

from pydantic import ValidationError

from ..execution.results.charts import (
    MAX_LINE_POINTS,
    MAX_ROWS_READ,
    ChartAnswer,
    design_chart,
    draw_chart,
)
from ..execution.results.full_result import (
    MAX_PAGE_ROWS,
    FileKind,
    ResultRowsPage,
    ResultTooBigError,
    page_of_rows,
    result_file,
)
from ..execution.results.previews import ResultPreview
from ..execution.results.reader import (
    ExecutionPreviewReader,
    ExecutionResultReader,
    ResultRows,
    ResultUnavailableError,
)
from ..execution.results.serialization import ResultSerializationError
from ..models.executions import AnalysisExecution, ExecutionStatus
from ..models.plans import AnalysisPlan
from ..repositories.executions import (
    ExecutionNotFoundError,
    ExecutionRepository,
)


logger = logging.getLogger(__name__)


def _knows_charts(plan: AnalysisPlan) -> bool:
    """Return whether the planner could choose a chart when it made this plan.

    It can since version 2.8 of its instructions. An older answer has no chart, and
    nothing was left out of it, so it gets no line that says why.
    """

    try:
        major, minor = (int(part) for part in plan.prompt_version.split(".")[:2])
    except ValueError:
        return False
    return (major, minor) >= (2, 8)


class ExecutionReadService:
    """Tenant-scoped reads of durable execution records and their previews."""

    def __init__(
        self,
        *,
        repository: ExecutionRepository,
        preview_reader: ExecutionPreviewReader | None = None,
        result_reader: ExecutionResultReader | None = None,
        max_chart_points: int = MAX_LINE_POINTS,
    ) -> None:
        self._repository = repository
        self._preview_reader = preview_reader
        self._result_reader = result_reader
        self._max_chart_points = max_chart_points

    @property
    def previews_available(self) -> bool:
        """Whether this deployment can serve stored previews at all."""

        return self._preview_reader is not None

    async def get_for_run(
        self,
        *,
        user_id: str,
        run_id: str,
        execution_id: str | None = None,
    ) -> AnalysisExecution:
        """Return the execution this run currently holds.

        `execution_id` is what the run itself points to, never something that a
        client sent. It can belong to an earlier run of the same user: a
        calculation that was done before is reused, not repeated.
        """

        if execution_id:
            execution = await self._repository.get_by_id(
                user_id=user_id,
                execution_id=execution_id,
            )
            if execution is not None:
                return execution

        execution = await self._repository.get_for_run(
            user_id=user_id,
            run_id=run_id,
        )
        if execution is None:
            raise ExecutionNotFoundError(
                "this run has no execution record"
            )
        return execution

    async def read_preview(
        self,
        *,
        user_id: str,
        run_id: str,
        execution_id: str | None = None,
    ) -> tuple[AnalysisExecution, ResultPreview]:
        """Return the execution and the bounded preview it published.

        The preview is returned as it was stored, not re-derived: it was
        already bounded and redacted through the privacy gateway when the
        result was published (9.9.1), and deriving it a second time here would
        mean two policies that can disagree about one result.

        Parsing happens here rather than at the route, so a stored document
        that no longer satisfies the bounds is one vocabulary of failure —
        "this result cannot be read" — instead of an unhandled validation error
        surfacing as a 500.
        """

        execution = await self.get_for_run(
            user_id=user_id,
            run_id=run_id,
            execution_id=execution_id,
        )
        if self._preview_reader is None:
            raise ResultUnavailableError(
                "this deployment does not have result storage configured"
            )
        if execution.status is not ExecutionStatus.SUCCEEDED:
            # A reserved, running or failed execution has no published bundle.
            # Saying so is more useful than a download error from the store.
            raise ResultUnavailableError(
                "this execution has not published a result"
            )
        document = await self._preview_reader.read_preview(execution)
        try:
            preview = ResultPreview.model_validate(document)
        except ValidationError as error:
            raise ResultUnavailableError(
                "the stored preview does not satisfy the preview contract"
            ) from error
        return execution, preview

    async def read_chart(
        self,
        *,
        user_id: str,
        run_id: str,
        execution_id: str | None = None,
        plan: AnalysisPlan | None,
        question: str,
        mixed_units: bool = False,
    ) -> tuple[AnalysisExecution, ChartAnswer]:
        """Return the chart under this run's result, filled from the full result.

        The plan comes from the caller, and it is the plan of this run. An equal
        calculation is reused, and its record names the plan of the first question
        that needed it. That one may have asked for bars where this one wants a line.

        Whatever is wrong with a chart, the table and its sentence stay: they are
        read on their own, and a mistake here only means that there is no chart.
        """

        execution = await self.get_for_run(
            user_id=user_id,
            run_id=run_id,
            execution_id=execution_id,
        )
        if self._result_reader is None:
            raise ResultUnavailableError(
                "this deployment does not have result storage configured"
            )
        if execution.status is not ExecutionStatus.SUCCEEDED:
            raise ResultUnavailableError(
                "this execution has not published a result"
            )
        if plan is None or not _knows_charts(plan):
            return execution, ChartAnswer()
        try:
            design = design_chart(
                choice=plan.chart,
                question=question,
                columns=execution.result_columns,
                steps=plan.steps,
                mixed_units=mixed_units,
            )
            if isinstance(design, ChartAnswer):
                return execution, design
            if execution.metrics.output_rows > MAX_ROWS_READ:
                reason = "No chart, because the result has too many rows."
                return execution, ChartAnswer(
                    reason=reason if design.asked_for else None
                )
            result = await self._result_reader.read(execution)
            # A scatter chart and a histogram go through every row, up to 100,000.
            # In another thread, the backend answers other requests meanwhile.
            return execution, await asyncio.to_thread(
                draw_chart,
                design,
                result.rows,
                result.columns,
                max_points=self._max_chart_points,
            )
        except ResultUnavailableError:
            raise
        except Exception as error:
            # Only the type: the message can hold a value from the table.
            logger.warning(
                "No chart for a result. error_code=%s",
                type(error).__name__,
            )
            return execution, ChartAnswer()

    async def read_rows(
        self,
        *,
        user_id: str,
        run_id: str,
        execution_id: str | None = None,
        offset: int = 0,
        limit: int = MAX_PAGE_ROWS,
    ) -> tuple[AnalysisExecution, ResultRowsPage]:
        """Return some rows of this run's full result, from `offset` on.

        The sample stops at 20 rows. This is for the table that the user opens to see
        the rest (P23 in docs/known-problems.md).
        """

        execution, result = await self._full_result(
            user_id=user_id,
            run_id=run_id,
            execution_id=execution_id,
        )
        page = await _apart(
            page_of_rows,
            result.rows,
            result.columns,
            row_count=result.row_count,
            offset=offset,
            limit=limit,
        )
        return execution, page

    async def read_file(
        self,
        *,
        user_id: str,
        run_id: str,
        execution_id: str | None = None,
        kind: FileKind,
    ) -> tuple[AnalysisExecution, bytes]:
        """Return this run's full result as an Excel or a CSV file."""

        execution, result = await self._full_result(
            user_id=user_id,
            run_id=run_id,
            execution_id=execution_id,
        )
        content = await _apart(
            result_file,
            kind,
            result.rows,
            result.columns,
            row_count=result.row_count,
        )
        return execution, content

    async def _full_result(
        self,
        *,
        user_id: str,
        run_id: str,
        execution_id: str | None,
    ) -> tuple[AnalysisExecution, ResultRows]:
        execution = await self.get_for_run(
            user_id=user_id,
            run_id=run_id,
            execution_id=execution_id,
        )
        if self._result_reader is None:
            raise ResultUnavailableError(
                "this deployment does not have result storage configured"
            )
        if execution.status is not ExecutionStatus.SUCCEEDED:
            raise ResultUnavailableError(
                "this execution has not published a result"
            )
        return execution, await self._result_reader.read(execution)


async def _apart(function, /, *args, **settings):
    """Read a stored result in another thread, so that the backend stays awake.

    Its rows are unpacked and read while they are used, and that takes a moment for a
    big result. A stored file that can't be read is a result that isn't there.
    """

    try:
        return await asyncio.to_thread(function, *args, **settings)
    except ResultTooBigError:
        raise
    except ResultSerializationError as error:
        raise ResultUnavailableError(str(error)) from error
    except (OSError, EOFError, ValueError, zlib.error) as error:
        # Only the type: the message can hold a value from the table.
        logger.warning(
            "A stored result can't be read. error_code=%s",
            type(error).__name__,
        )
        raise ResultUnavailableError(
            "the stored result could not be read"
        ) from error


__all__ = ["ExecutionReadService"]
