"""What kept the data-analysis agent from answering any question.

docs/known-problems.md describes five problems, P2 to P6. They sat one behind the
other, so every question failed. Each has its own tests here, and the last test
sends one question through the whole backend, the way the page does.

No test here calls a paid service. The AI replies come from a small server on
this computer, and MongoDB is a temporary one (see tests/temporary_mongodb.py).
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any
from uuid import uuid4

import polars as pl
from langchain_core.messages import AIMessage
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import MongoClient

from db.indexes.analysis import ensure_analysis_indexes
from db.models.structured_table import StructuredTable
from scripts.data_analysis_agent.analysis.models import MaterializationType
from scripts.data_analysis_agent.analysis.services.preparation import (
    DeterministicDatasetTransformer,
    build_cleaning_recipe,
)
from scripts.data_analysis_agent.analysis.services.profiling import inference
from scripts.data_analysis_agent.runtime.execution import NativeExecutionService
from scripts.data_analysis_agent.runtime.execution.contracts import (
    NATIVE_SUPPORTED_OPERATIONS,
    ExecutionFailureCode,
)
from scripts.data_analysis_agent.runtime.execution.native import staging
from scripts.data_analysis_agent.runtime.execution.native.engine import (
    result_content_hash,
)
from scripts.data_analysis_agent.runtime.models import (
    WorkbookRangeSnapshot,
    canonical_snapshot_hash,
)
from scripts.data_analysis_agent.runtime.models.capabilities import (
    NATIVE_SPREADSHEET_OPERATIONS,
)
from scripts.data_analysis_agent.runtime.models.executions import (
    ExecutionMetrics,
    ExecutionStatus,
)
from scripts.data_analysis_agent.runtime.models.patches import (
    PatchApprovalCommand,
    PatchStatus,
)
from scripts.data_analysis_agent.runtime.models.plans import (
    AggregateMetric,
    AggregateStep,
    ComposeResponseStep,
    PlanDataType,
    PlanExecutor,
    PlanStepEstimate,
    SortKey,
    SortRowsStep,
)
from scripts.data_analysis_agent.runtime.models.reservations import (
    ReservationStatus,
)
from scripts.data_analysis_agent.runtime.models.runs import AnalysisMode
from scripts.data_analysis_agent.runtime.planning.context import _plan_column
from scripts.data_analysis_agent.runtime.planning.planner import (
    PLANNER_SYSTEM_PROMPT,
    JsonPlanner,
    PlannerOutputError,
    TypedAnalysisPlanner,
    _planner_output_contract,
)
from scripts.data_analysis_agent.runtime.planning.validation import (
    AnalysisPlanValidator,
)
from scripts.data_analysis_agent.runtime.repositories.executions import (
    MongoExecutionRepository,
)
from scripts.data_analysis_agent.runtime.repositories.patches import (
    MongoPatchProposalRepository,
)
from scripts.data_analysis_agent.runtime.repositories.reservations import (
    MongoSpatialReservationRepository,
    SpatialReservationConflictError,
)
from tests.temporary_mongodb import temporary_mongodb_uri
from tests.test_data_analysis_artifact_storage import InMemoryBlobStore
from tests.test_data_analysis_phase8_planning import _context, _draft, _proposal
from tests.test_data_analysis_phase9_application import (
    _RUN_ID as PATCH_RUN_ID,
    compile_result,
    proposal,
    receipt,
)
from tests.test_data_analysis_phase9_durability import build_service, column
from tests.test_data_analysis_phase9_execution import (
    ENGINE_READY,
    _plan,
    _run_state,
    _StubResolver,
)
from tests.test_data_analysis_phase9_execution_api import _artifacts, _execution
from tests.test_data_analysis_phase9_native_engine import (
    NativeEngineTestCase,
    _estimate,
    _provenance,
)
from tests.test_data_analysis_phase9_placement import (
    _NOW as RESERVATION_TIME,
    _RUN_B as OTHER_RUN_ID,
    reservation,
)
from tests.test_data_analysis_preparation import _dataset_and_profile, _raw_table
from tests.test_data_analysis_runtime_runs import _Collection, _Database


_BACKEND = Path(__file__).resolve().parents[1]
_INTERNAL_SECRET = "test-only"


class _ScriptedModels:
    """Stands in for OpenRouter: fixed replies, from this computer, for free."""

    def __init__(self, reply: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        requests: list[dict[str, Any]] = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                size = int(self.headers["Content-Length"])
                request = json.loads(self.rfile.read(size))
                requests.append(request)
                question = json.loads(request["messages"][-1]["content"])
                body = json.dumps(
                    {
                        "id": "test",
                        "object": "chat.completion",
                        "created": 0,
                        "model": request["model"],
                        "choices": [
                            {
                                "index": 0,
                                "finish_reason": "stop",
                                "message": {
                                    "role": "assistant",
                                    "content": json.dumps(reply(question)),
                                },
                            }
                        ],
                        "usage": {
                            "prompt_tokens": 10,
                            "completion_tokens": 5,
                            "total_tokens": 15,
                        },
                    }
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: object) -> None:
                return None

        self.requests = requests
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self._server.server_port}/v1"

    def __enter__(self) -> "_ScriptedModels":
        Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()


def _run_apart(function: str, *, seconds: int, **settings: str) -> dict[str, Any]:
    """Run one function of this file in its own process; return what it prints.

    Settings are read once, when the code is imported, so a test with settings of
    its own needs a new process. It also gets none of the developer's real keys,
    and if the backend freezes, it is stopped instead of waited for.
    """

    environment = {
        name: os.environ[name]
        for name in ("PATH", "HOME", "TMPDIR", "SYSTEMROOT")
        if name in os.environ
    }
    environment.update(
        PYTHON_DOTENV_DISABLED="1",
        PYTHONWARNINGS="ignore",
        OPENROUTER_API_KEY="test-only",
        **settings,
    )
    module = "tests.test_data_analysis_answer_path"
    try:
        finished = subprocess.run(
            [sys.executable, "-c", f"from {module} import {function} as f; f()"],
            cwd=_BACKEND,
            env=environment,
            capture_output=True,
            text=True,
            timeout=seconds,
        )
    except subprocess.TimeoutExpired:
        raise AssertionError(
            f"{function} was still busy after {seconds} seconds"
        ) from None
    if finished.returncode != 0:
        raise AssertionError(f"{function} failed:\n{finished.stderr[-3_000:]}")
    return json.loads(finished.stdout.strip().splitlines()[-1])


# --------------------------------------------------------------------------- P2


def _plan_one_question() -> None:
    invocation = asyncio.run(TypedAnalysisPlanner().propose(_context()))
    print(
        json.dumps(
            {
                "steps": [step.kind for step in invocation.proposal.steps],
                "tokens": invocation.token_usage.total_tokens,
            }
        )
    )


class PlanningRequestTests(unittest.IsolatedAsyncioTestCase):
    """P2: the backend froze before it contacted the model."""

    def test_the_real_planner_setup_gets_its_answer(self) -> None:
        plan = _proposal().model_dump(mode="json")

        with _ScriptedModels(lambda _question: plan) as models:
            result = _run_apart(
                "_plan_one_question",
                seconds=30,
                OPENROUTER_BASE_URL=models.address,
            )

        self.assertEqual(result, {"steps": ["filter_rows"], "tokens": 15})
        self.assertEqual(len(models.requests), 1)
        self.assertEqual(
            models.requests[0]["response_format"],
            {"type": "json_object"},
        )

    async def test_a_reply_that_is_not_a_plan_is_still_refused(self) -> None:
        class Model:
            def __init__(self, text: str) -> None:
                self.text = text

            def bind(self, **_settings: object) -> "Model":
                return self

            async def ainvoke(self, _messages: object) -> AIMessage:
                return AIMessage(content=self.text)

        for text in ("Here is your plan!", "{}", '{"intent": "x", "steps": 5}'):
            with self.subTest(text):
                planner = TypedAnalysisPlanner(JsonPlanner(Model(text)))
                with self.assertRaises(PlannerOutputError) as refused:
                    await planner.propose(_context())
                self.assertEqual(refused.exception.code, "planner_schema_invalid")


# --------------------------------------------------------------------------- P3


class StoredCalculationTests(unittest.IsolatedAsyncioTestCase):
    """P3: a stored record couldn't be read, because MongoDB adds an `_id`."""

    async def asyncSetUp(self) -> None:
        self.database = _Database()
        self.database.collections["analysis_executions"] = _Collection(
            "analysis_executions"
        )

    async def test_a_calculation_can_be_read_back_at_every_step(self) -> None:
        store = MongoExecutionRepository(self.database)
        run_id = str(uuid4())
        reserved = await store.reserve(_execution(run_id=run_id))
        same_key = await store.reserve(_execution(run_id=run_id))
        running = await store.start(
            execution=reserved,
            worker_id="worker-1",
            fencing_token=1,
        )
        finished = await store.publish(
            execution=running,
            content_hash="f" * 64,
            columns=(column("region", PlanDataType.STRING),),
            artifacts=_artifacts(),
            metrics=ExecutionMetrics(output_rows=4),
        )

        self.assertEqual(same_key.execution_id, reserved.execution_id)
        self.assertEqual(finished.status, ExecutionStatus.SUCCEEDED)
        for found in (
            await store.get_for_run(user_id="user-1", run_id=run_id),
            await store.get_by_id(
                user_id="user-1",
                execution_id=reserved.execution_id,
            ),
            await store.get_by_key(
                user_id="user-1",
                execution_key=reserved.execution_key,
            ),
        ):
            self.assertEqual(found, finished)


class StoredRecordsInMongoDBTests(StoredCalculationTests):
    """The same check on a real MongoDB, plus the two stores behind Edit mode."""

    async def asyncSetUp(self) -> None:
        # The same date settings as db/mongodb.py.
        self.client = AsyncIOMotorClient(
            temporary_mongodb_uri(),
            tz_aware=True,
            tzinfo=timezone.utc,
        )
        self.database = self.client[f"docmind_answer_path_test_{uuid4().hex}"]
        await ensure_analysis_indexes(self.database)

    async def asyncTearDown(self) -> None:
        await self.client.drop_database(self.database.name)
        self.client.close()

    async def test_a_suggested_edit_can_be_read_back_at_every_step(self) -> None:
        store = MongoPatchProposalRepository(self.database)
        owner = {"user_id": "user-1", "run_id": PATCH_RUN_ID}
        created = await store.create(proposal(await compile_result()))
        again = await store.create(proposal(await compile_result()))
        current = await store.get_current(**owner)
        decided = await store.decide(
            **owner,
            command=PatchApprovalCommand(
                decision="approve",
                binding=created.binding,
                decision_id="decision-00000001",
            ),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        applied = await store.record_application(**owner, receipt=receipt(decided))
        found = await store.get(**owner, patch_id=created.patch_id)

        self.assertEqual(again.patch.patch_hash, created.patch.patch_hash)
        self.assertEqual(current.status, PatchStatus.AWAITING_APPROVAL)
        self.assertEqual(decided.status, PatchStatus.APPROVED)
        self.assertEqual(applied.status, PatchStatus.APPLIED)
        self.assertEqual(found, applied)

    async def test_an_expired_edit_can_be_read_back(self) -> None:
        store = MongoPatchProposalRepository(self.database)
        created = await store.create(proposal(await compile_result()))

        expired = await store.mark_status(
            user_id="user-1",
            run_id=PATCH_RUN_ID,
            patch_id=created.patch_id,
            revision=created.revision,
            status=PatchStatus.EXPIRED,
        )

        self.assertEqual(expired.status, PatchStatus.EXPIRED)

    async def test_a_reserved_range_can_be_read_back_at_every_step(self) -> None:
        store = MongoSpatialReservationRepository(self.database)
        first = await store.reserve(reservation())
        again = await store.reserve(reservation())
        with self.assertRaises(SpatialReservationConflictError) as refused:
            await store.reserve(
                reservation(run_id=OTHER_RUN_ID, patch_id="patch-b")
            )
        active = await store.list_active(
            user_id="user-1",
            workbook_id="wb-1",
            now=RESERVATION_TIME,
        )
        released = await store.release(
            user_id="user-1",
            reservation_id=first.reservation_id,
            status=ReservationStatus.RELEASED,
        )

        self.assertEqual(again.reservation_id, first.reservation_id)
        self.assertEqual(
            [item.reservation_id for item in refused.exception.conflicts],
            [first.reservation_id],
        )
        self.assertEqual(
            [item.reservation_id for item in active],
            [first.reservation_id],
        )
        self.assertEqual(released.status, ReservationStatus.RELEASED)


# --------------------------------------------------------------------------- P4


class SavedResultTests(NativeEngineTestCase):
    """P4: a sorted result was refused, although its numbers were right."""

    columns = (
        column("region", PlanDataType.STRING),
        column("sales", PlanDataType.DECIMAL),
    )
    rows = tuple(
        {"region": region, "sales": sales}
        for region, sales in (
            ("North", 100.5),
            ("South", 140.0),
            ("East", 90.0),
            ("North", 130.0),
            ("South", 70.25),
        )
    )
    totals = AggregateStep(
        step_id="totals",
        executor=PlanExecutor.NATIVE,
        input_alias="src",
        output_alias="totals",
        group_by=("region",),
        metrics=(
            AggregateMetric(
                input_column_key="sales",
                function="sum",
                output_column=column("total", PlanDataType.DECIMAL),
            ),
        ),
        expected_schema=(columns[0], column("total", PlanDataType.DECIMAL)),
        estimate=_estimate(5),
        provenance=_provenance(),
    )
    ranking = SortRowsStep(
        step_id="ranking",
        depends_on=("totals",),
        executor=PlanExecutor.NATIVE,
        input_alias="totals",
        output_alias="ranking",
        keys=(SortKey(column_key="total", direction="descending"),),
        expected_schema=totals.expected_schema,
        estimate=_estimate(3),
        provenance=_provenance(),
    )

    def _calculate(self, *steps: AggregateStep | SortRowsStep):
        result = self.run_recipe(
            steps,
            self.columns,
            self.rows,
            result_alias=steps[-1].output_alias,
        )
        self.assertTrue(result.succeeded, result.failure_message)
        return result

    def test_the_fingerprint_matches_the_saved_file(self) -> None:
        for steps in ((self.totals,), (self.totals, self.ranking)):
            with self.subTest(steps[-1].step_id):
                result = self._calculate(*steps)

                saved = pl.read_ipc(result.ipc_path)

                self.assertEqual(
                    result.content_hash,
                    result_content_hash(saved, result.result_columns),
                )

    def test_a_changed_file_is_still_caught(self) -> None:
        result = self._calculate(self.totals)

        changed = pl.read_ipc(result.ipc_path).with_columns(pl.col("total") + 1)

        self.assertNotEqual(
            result.content_hash,
            result_content_hash(changed, result.result_columns),
        )


class PublishedResultTests(unittest.IsolatedAsyncioTestCase):
    async def test_grouped_totals_are_published(self) -> None:
        service, store, _repository = build_service()
        plan = _plan()
        company, revenue = plan.input_datasets[0].columns
        total = revenue.model_copy(update={"key": "total", "label": "Total"})
        plan = plan.model_copy(
            update={
                "steps": (
                    AggregateStep(
                        step_id="totals",
                        executor=PlanExecutor.NATIVE,
                        input_alias="input_1",
                        output_alias="totals",
                        group_by=(company.key,),
                        metrics=(
                            AggregateMetric(
                                input_column_key=revenue.key,
                                function="sum",
                                output_column=total,
                            ),
                        ),
                        expected_schema=(company, total),
                        estimate=_estimate(8),
                        provenance=_provenance(),
                    ),
                )
            }
        )

        outcome = await service.execute(plan=plan, run=_run_state(plan))

        self.assertTrue(outcome.succeeded, outcome.failure_message)
        self.assertTrue(outcome.published)
        self.assertEqual(outcome.row_count, 8)
        self.assertEqual(store.upload_count, 4)


# --------------------------------------------------------------------------- P5


def _as_the_engine_reads_it(**sheet: tuple[str, list[Any]]) -> dict[str, list[Any]]:
    """Take a sheet through typing and cleaning, up to what the engine reads.

    Each column is `name=(declared type, values)`.
    """

    names = tuple(sheet)
    raw = _raw_table(
        "sheet",
        columns=[
            {"key": name, "label": name.title(), "type": declared}
            for name, (declared, _values) in sheet.items()
        ],
        rows=[
            dict(zip(names, values, strict=True))
            for values in zip(*(values for _, values in sheet.values()), strict=True)
        ],
    )
    dataset, profile = _dataset_and_profile(raw)
    dataset = dataset.model_copy(update={"source_type": "spreadsheet_range"})
    table = StructuredTable.model_validate(raw)
    recipe = build_cleaning_recipe(dataset=dataset, profile=profile)
    rows = table.rows
    if recipe.materialization is MaterializationType.MATERIALIZED_DATASET:
        rows = (
            DeterministicDatasetTransformer()
            .transform(dataset=dataset, profile=profile, table=table, recipe=recipe)
            .rows
        )
    columns = tuple(_plan_column(item) for item in recipe.output_columns)
    return staging.build_frame(columns, rows).to_dict(as_series=False)


class CleanedValueTests(unittest.IsolatedAsyncioTestCase):
    """P5: a sheet that needed cleaning lost every number."""

    region = ("string", ["North", "South", "East", "West"])

    def test_cleaned_numbers_keep_their_values(self) -> None:
        # The months make this sheet need cleaning, which rewrites every number.
        loaded = _as_the_engine_reads_it(
            region=self.region,
            month=("string", ["2025-01", "2025-02", "2025-03", "2025-04"]),
            units=("number", [3, 5, -2, 0]),
            price=("number", [9.99, 0.1, 1234567.25, -5.5]),
            sales=("string", ["$1,200", "$950", "$1,310.50", "$80"]),
            refunds=("string", ["(300)", "0", "(1,250)", "45"]),
            growth=("string", ["12.5%", "-3%", "0%", "7%"]),
            stock=("number", [10, None, 12, 13]),
        )

        self.assertEqual(loaded["units"], [3, 5, -2, 0])
        self.assertEqual(loaded["price"], [9.99, 0.1, 1234567.25, -5.5])
        self.assertEqual(loaded["sales"], [1200.0, 950.0, 1310.5, 80.0])
        self.assertEqual(loaded["refunds"], [-300, 0, -1250, 45])
        self.assertEqual(loaded["growth"], [12.5, -3.0, 0.0, 7.0])
        self.assertEqual(loaded["stock"], [10, None, 12, 13])

    def test_a_clean_sheet_keeps_its_values_too(self) -> None:
        loaded = _as_the_engine_reads_it(
            region=self.region,
            sales=("number", [100, 140, 90, 120]),
            paid=("string", ["Yes", "no", "Yes", "No"]),
        )

        self.assertEqual(loaded["sales"], [100, 140, 90, 120])
        self.assertEqual(loaded["paid"], [True, False, True, False])

    def test_text_with_a_unit_stays_text(self) -> None:
        # The "%" used to turn this whole column into a number, and so into blanks.
        offers = ["10%", "BOGO", "15%", "free"]

        loaded = _as_the_engine_reads_it(
            region=self.region,
            discount=("string", offers),
            sales=("number", [100, 140, 90, 120]),
        )

        self.assertEqual(loaded["discount"], offers)

    def test_an_empty_column_does_not_stop_the_others(self) -> None:
        loaded = _as_the_engine_reads_it(
            region=self.region,
            sales=("number", [100, 140, 90, 120]),
            notes=("string", [None, None, None, None]),
        )

        self.assertEqual(loaded["sales"], [100, 140, 90, 120])
        self.assertEqual(loaded["notes"], [None, None, None, None])

    def test_a_value_that_is_not_a_number_is_never_left_blank(self) -> None:
        too_long = "9" * 400
        for data_type, value in (
            (PlanDataType.DECIMAL, "#DIV/0!"),
            (PlanDataType.CURRENCY, "pending"),
            (PlanDataType.PERCENTAGE, True),
            (PlanDataType.NUMBER, "nan"),
            (PlanDataType.DECIMAL, too_long),
            (PlanDataType.INTEGER, "7.5"),
            (PlanDataType.INTEGER, 7.5),
            (PlanDataType.INTEGER, 2**63),
        ):
            with self.subTest(data_type=data_type.value, value=str(value)[:10]):
                with self.assertRaisesRegex(
                    staging.StagingError,
                    "The column 'Net Sales' has a value that can't be read",
                ) as stopped:
                    staging.build_frame(
                        (column("net_sales", data_type),),
                        [{"net_sales": 1}, {"net_sales": value}],
                    )
                self.assertNotIn(str(value), str(stopped.exception))

    async def test_the_run_says_which_column_it_could_not_read(self) -> None:
        class SheetWithAnErrorCell(_StubResolver):
            async def resolve(self, **request: Any):
                (sheet,) = await super().resolve(**request)
                broken = {**sheet.rows[0], "revenue": "#DIV/0!"}
                return (replace(sheet, rows=(broken, *sheet.rows[1:])),)

        plan = _plan()
        service = NativeExecutionService(
            resolver=SheetWithAnErrorCell(rows_per_dataset=3),
            capabilities=ENGINE_READY,
        )

        outcome = await service.execute(plan=plan, run=_run_state(plan))

        self.assertFalse(outcome.succeeded)
        self.assertEqual(outcome.failure_code, ExecutionFailureCode.SCHEMA_MISMATCH)
        self.assertIn("The column 'Revenue'", outcome.failure_message)

    def test_yes_and_no_mean_the_same_as_in_the_profiler(self) -> None:
        words = staging._BOOLEAN_WORDS

        self.assertEqual(
            {word for word, meaning in words.items() if meaning},
            inference._BOOLEAN_TRUE,
        )
        self.assertEqual(
            {word for word, meaning in words.items() if not meaning},
            inference._BOOLEAN_FALSE,
        )


# --------------------------------------------------------------------------- P6


class OfferedStepTests(unittest.TestCase):
    """P6: plans used a step that nothing can run, and ended without a result."""

    def test_the_planner_is_only_offered_steps_that_can_run(self) -> None:
        contract = _planner_output_contract()
        offered = {
            contract["$defs"][step["$ref"].rsplit("/", 1)[-1]]["properties"][
                "kind"
            ]["const"]
            for step in contract["properties"]["steps"]["items"]["oneOf"]
        }

        self.assertEqual(offered, NATIVE_SUPPORTED_OPERATIONS)
        self.assertEqual(
            set(NATIVE_SPREADSHEET_OPERATIONS),
            NATIVE_SUPPORTED_OPERATIONS,
        )
        self.assertNotIn("compose", PLANNER_SYSTEM_PROMPT.lower())

    def test_a_plan_with_a_written_answer_is_refused(self) -> None:
        context = _context(mode=AnalysisMode.ANALYSE)
        base = _proposal(with_write=False)
        written = ComposeResponseStep(
            step_id="write_answer",
            depends_on=("filter_revenue",),
            executor=PlanExecutor.NATIVE,
            input_aliases=("filtered_revenue",),
            output_alias="answer",
            response_format="markdown",
            estimate=PlanStepEstimate(rows_scanned=1, duration_seconds=1),
            provenance=base.steps[0].provenance,
        )

        report = AnalysisPlanValidator().validate(
            draft=_draft(
                context,
                base.model_copy(update={"steps": (*base.steps, written)}),
            ),
            context=context,
        )

        self.assertFalse(report.valid)
        self.assertIn(
            "capability_not_available",
            {issue.code for issue in report.errors},
        )


# --------------------------------------------------------------- the whole path


_SHEET = (
    ("Date", "Region", "Product", "Units", "Sales"),
    # The page sends a date cell as Excel stores it: a count of days.
    (45658, "North", "Laptop", 2, 1800.5),
    (45659, "South", "Phone", 5, 2500),
    (45672, "East", "Tablet", 3, 900),
    (45689, "North", "Phone", 4, 2000),
    (45690, "West", "Laptop", 1, 900.25),
    (45703, "South", "Tablet", 6, 1800),
    (45717, "East", "Laptop", 2, 1800),
    (45730, "North", "Tablet", 7, None),
)
_QUESTION = "Show sales by region"


def _request_from_the_page() -> dict[str, Any]:
    rows, width = len(_SHEET), len(_SHEET[0])
    blank = [[None] * width for _ in range(rows)]
    kinds = [["string"] * width] + [
        [
            "blank" if value is None else kind
            for value, kind in zip(
                row,
                ("date", "string", "string", "number", "number"),
                strict=True,
            )
        ]
        for row in _SHEET[1:]
    ]
    formats = [[None] * width] + [
        ["yyyy-mm-dd", None, None, None, None] for _ in _SHEET[1:]
    ]
    snapshot = WorkbookRangeSnapshot(
        range_a1=f"A1:E{rows}",
        values=_SHEET,
        formulas=blank,
        cell_types=kinds,
        number_formats=formats,
        column_headers=_SHEET[0],
        header_row_index=0,
        row_count=rows,
        column_count=width,
    )
    return {
        "request_version": "1",
        "workspace_id": "workspace-1",
        "mode": "ask",
        "privacy_mode": "standard",
        "prompt": _QUESTION,
        "active_artifact": {
            "client_artifact_id": "workbook-1",
            "artifact_type": "spreadsheet",
            "name": "Sales 2025",
        },
        "spreadsheet_context": {
            "workbook_id": "workbook-1",
            "workbook_name": "Sales 2025",
            "client_revision": 1,
            "worksheet_id": "sheet-1",
            "worksheet_name": "Sheet1",
            "selected_range": None,
            "used_range": snapshot.range_a1,
            "snapshot_range": snapshot.range_a1,
            "snapshot_hash": canonical_snapshot_hash(snapshot),
            "snapshot": snapshot.model_dump(mode="json"),
            "snapshot_artifact_version_id": None,
            "locale": "en-US",
            "timezone": "UTC",
            "captured_at": datetime.now(timezone.utc).isoformat(),
        },
        "selected_document_ids": [],
        "client_capabilities": {"sse": True},
    }


def _well_behaved_model(question: dict[str, Any]) -> dict[str, Any]:
    """Reply the way a good model does at each of the agent's AI steps."""

    if "planning_context" in question:
        sheet = question["planning_context"]["input_datasets"][0]
        by_label = {item["label"]: item for item in sheet["columns"]}
        region, sales = by_label["Region"], by_label["Sales"]
        total = {**sales, "key": "total_sales", "label": "Total sales"}
        return {
            "intent": "Total sales for each region.",
            "assumptions": [],
            "steps": [
                {
                    "kind": "aggregate",
                    "step_id": "total_by_region",
                    "executor": "native",
                    "input_alias": sheet["alias"],
                    "output_alias": "sales_by_region",
                    "group_by": [region["key"]],
                    "metrics": [
                        {
                            "input_column_key": sales["key"],
                            "function": "sum",
                            "output_column": total,
                        }
                    ],
                    "expected_schema": [region, total],
                    "estimate": {
                        "rows_scanned": sheet["row_count"],
                        "duration_seconds": 1,
                    },
                }
            ],
            "write_intents": [],
            "expected_artifacts": [],
        }
    if "pairs" in question:
        return {
            "resolutions": [
                {
                    "pair_id": pair["pair_id"],
                    "decision": "match",
                    "confidence": 0.95,
                    "reason": "Same name.",
                }
                for pair in question["pairs"]
            ]
        }
    return {
        "operation": "aggregation",
        "requirements": [
            {
                "kind": kind,
                "name": name,
                "aliases": [],
                "required": True,
                "expected_data_type": data_type,
                "unit": None,
                "entity_names": [],
                "filter_operator": None,
                "filter_values": [],
            }
            for kind, name, data_type in (
                ("metric", "Sales", "number"),
                ("dimension", "Region", "string"),
            )
        ],
        "groupings": ["Region"],
        "expected_granularity": "region",
        "requires_join": False,
        "requires_all_selected_documents": False,
        "source_evidence_required": True,
        "table_evidence_required": True,
        "text_evidence_acceptable": False,
    }


def _answer_one_question() -> None:
    """Start the real app in this process, ask one question, print the answer."""

    from fastapi.testclient import TestClient

    import main
    from scripts.data_analysis_agent.analysis.repositories import datasets
    from scripts.data_analysis_agent.runtime import bootstrap
    from scripts.migrate_phase8_indexes import _migrate

    if asyncio.run(_migrate()) != 0:
        raise SystemExit("the index update failed")
    # Uploaded files are the one thing that is kept in memory.
    files = InMemoryBlobStore()
    for module in (bootstrap, datasets):
        module.CloudinaryArtifactBlobStore = lambda _config: files

    headers = {"x-user-id": "user-1", "x-internal-secret": _INTERNAL_SECRET}
    with TestClient(main.app, headers=headers) as page:
        created = page.post(
            "/analysis/runs",
            json=_request_from_the_page(),
            headers={"idempotency-key": str(uuid4())},
        )
        created.raise_for_status()
        address = f"/analysis/runs/{created.json()['run']['run_id']}"
        deadline = time.monotonic() + 40
        while True:
            reply = page.get(address).json()
            run = reply.get("run", reply)
            if run["status"] not in {"created", "active", "waiting"}:
                break
            if time.monotonic() > deadline:
                break
            time.sleep(0.1)
        preview = page.get(f"{address}/execution/preview").json()
    print(json.dumps({"run": run, "result": preview}))


class WholeAnswerPathTests(unittest.TestCase):
    """The page's request, the real backend and MongoDB, and the finished table."""

    def test_sales_by_region_on_a_sheet_with_a_date_column(self) -> None:
        address = temporary_mongodb_uri()
        database = f"docmind_answer_path_test_{uuid4().hex}"
        self.addCleanup(MongoClient(address).drop_database, database)
        folder = self.enterContext(tempfile.TemporaryDirectory())
        with _ScriptedModels(_well_behaved_model) as models:
            answer = _run_apart(
                "_answer_one_question",
                seconds=60,
                MONGODB_URI=address,
                MONGODB_DB_NAME=database,
                OPENROUTER_BASE_URL=models.address,
                INTERNAL_API_SECRET=_INTERNAL_SECRET,
                CLOUDINARY_CLOUD_NAME="test-only",
                CLOUDINARY_API_KEY="test-only",
                CLOUDINARY_API_SECRET="test-only",
                QDRANT_PATH=folder,
            )

        self.assertEqual(
            (answer["run"]["status"], answer["run"]["errors_summary"]),
            ("succeeded", []),
        )
        expected = Counter()
        for _date, region, _product, _units, sales in _SHEET[1:]:
            expected[region] += sales or 0
        self.assertEqual(
            [list(row.values()) for row in answer["result"]["preview"]["rows"]],
            [[region, expected[region]] for region in sorted(expected)],
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
