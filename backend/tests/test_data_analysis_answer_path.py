"""What kept the data-analysis agent from giving the right answer.

docs/known-problems.md describes these problems. P2 to P6 sat one behind the other,
so every question failed. P7 and P8 stopped many questions, and P9 gave wrong
totals. P13 to P16 were dead ends after that: approving a plan, or asking the same
thing again. Most have their own tests here, and the last tests send questions
through the whole backend, the way the page does.

No test here calls a paid service. See tests/whole_backend.py.
"""

from __future__ import annotations

import asyncio
import json
import unittest
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import polars as pl
from langchain_core.messages import AIMessage
from motor.motor_asyncio import AsyncIOMotorClient

from db.indexes.analysis import ensure_analysis_indexes
from scripts.data_analysis_agent.analysis.models import (
    DatasetProfiles,
    EvidencePackage,
    MaterializationType,
    RetrievedTableReference,
)
from scripts.data_analysis_agent.analysis.services.hydration import (
    _pinned_dataset_reference,
)
from scripts.data_analysis_agent.analysis.services.preparation import (
    DeterministicDatasetTransformer,
    build_cleaning_recipe,
    select_preparation_evidence,
)
from scripts.data_analysis_agent.analysis.services.profiling import (
    DeterministicDatasetProfiler,
    inference,
)
from scripts.data_analysis_agent.analysis.services.sources import (
    open_sheet_is_the_source,
)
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
    DatasetColumn,
    TabularDataset,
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
    ArtifactWriteIntent,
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
from scripts.data_analysis_agent.runtime.planning.contracts import PlanningOutcome
from scripts.data_analysis_agent.runtime.planning.planner import (
    PLANNER_SYSTEM_PROMPT,
    JsonPlanner,
    PlannerOutputError,
    TypedAnalysisPlanner,
    _planner_output_contract,
)
from scripts.data_analysis_agent.runtime.planning.service import (
    AnalysisPlanningService,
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
from tests.test_data_analysis_phase7_runtime_adapter import _dataset_handle
from tests.test_data_analysis_phase8_planning import (
    _context,
    _ContextBuilder,
    _draft,
    _PlanningRepository,
    _proposal,
    _run,
    _service_draft,
)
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
from tests.test_data_analysis_preparation import (
    _assessment,
    _dataset_and_profile,
    _raw_table,
    _requirements,
)
from tests.test_data_analysis_runtime_runs import _Collection, _Database
from tests.whole_backend import (
    Question,
    ScriptedModels,
    ask_the_backend,
    notes_of,
    rows_of,
    run_apart,
    sentence_of,
)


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

        with ScriptedModels(lambda _question: plan) as models:
            result = run_apart(
                _plan_one_question,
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


    async def test_a_calculation_can_start_again_after_a_failure(self) -> None:
        """P16: it said "running", but still had the time and reason of the failure."""

        store = MongoExecutionRepository(self.database)
        first = await store.reserve(_execution(run_id=str(uuid4())))
        first = await store.start(
            execution=first,
            worker_id="worker-1",
            fencing_token=2,
        )
        failed = await store.fail(
            execution=first,
            code="input_unavailable",
            message="A table was gone.",
        )

        # The same question again. Its own count of attempts starts at one.
        again = await store.reserve(_execution(run_id=str(uuid4())))
        running = await store.start(
            execution=again,
            worker_id="worker-1",
            fencing_token=1,
        )

        self.assertEqual(again, failed)
        self.assertEqual(running.status, ExecutionStatus.RUNNING)
        self.assertIsNone(running.finished_at)
        self.assertIsNone(running.failure_code)
        self.assertIsNone(running.failure_message)
        self.assertGreaterEqual(running.started_at, failed.finished_at)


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

    async def test_two_questions_can_need_the_same_calculation_at_once(self) -> None:
        """P15: the second one took over the first one's record and made it fail."""

        class SlowResolver(_StubResolver):
            async def resolve(self, **request: Any):
                await asyncio.sleep(0.2)
                return await super().resolve(**request)

        service, store, _repository = build_service()
        service._resolver = SlowResolver(rows_per_dataset=8)
        plan = _plan()
        same_plan = plan.model_copy(
            update={"run_id": str(uuid4()), "plan_id": str(uuid4())}
        )

        outcomes = await asyncio.gather(
            service.execute(plan=plan, run=_run_state(plan)),
            service.execute(plan=same_plan, run=_run_state(same_plan)),
        )

        for outcome in outcomes:
            self.assertTrue(outcome.published, outcome.failure_message)
        self.assertEqual(len({outcome.content_hash for outcome in outcomes}), 1)


# --------------------------------------------------------------------------- P5


def _sheet_table(title: str = "sheet", /, **sheet: tuple[str, list[Any]]):
    """Return the rows, description and profile of a table in the open sheet.

    Each column is `name=(declared type, values)`.
    """

    handle = _dataset_handle()
    names = tuple(sheet)
    table = TabularDataset(
        dataset_id=title,
        user_id=handle.user_id,
        workspace_id=handle.workspace_id,
        source_type=handle.source_type,
        source_version=handle.source_version,
        title=title,
        columns=[
            DatasetColumn(
                key=name,
                label=name.title(),
                type=declared,
                source_index=index,
            )
            for index, (name, (declared, _values)) in enumerate(sheet.items())
        ],
        rows=[
            dict(zip(names, values, strict=True))
            for values in zip(*(values for _, values in sheet.values()), strict=True)
        ],
        locator=handle.locator,
    )
    dataset = _pinned_dataset_reference(
        handle=table.handle(storage=handle.storage),
        reference=RetrievedTableReference(
            table_id=title,
            document_id=table.source_container_id,
        ),
    )
    return table, dataset, DeterministicDatasetProfiler().profile(dataset, table)


def _as_the_engine_reads_it(**sheet: tuple[str, list[Any]]) -> dict[str, list[Any]]:
    """Take a sheet through typing and cleaning, up to what the engine reads."""

    table, dataset, profile = _sheet_table(**sheet)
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


# --------------------------------------------------------------------------- P7


class NormalWordingTests(unittest.IsolatedAsyncioTestCase):
    """P7: word rules stopped a question when no column had exactly that name."""

    @staticmethod
    def _table(rows: int):
        _table, dataset, profile = _sheet_table(
            f"{rows} rows",
            region=("string", [f"Region {row}" for row in range(rows)]),
            sales=("number", list(range(rows))),
        )
        return dataset, profile

    @staticmethod
    def _evidence_and_profiles(tables):
        datasets, profiles = zip(*tables, strict=True)
        return (
            EvidencePackage(
                run_id="run-1",
                status="complete",
                datasets=datasets,
                retrieved_table_count=len(datasets),
                hydrated_table_count=len(datasets),
            ),
            DatasetProfiles(
                profiler_version=profiles[0].profiler_version,
                status="complete",
                profiles=profiles,
                requested_count=len(profiles),
                profiled_count=len(profiles),
                cache_hit_count=0,
                generated_count=len(profiles),
            ),
        )

    def test_only_a_question_about_the_open_sheet_skips_the_word_rules(self) -> None:
        sheet = self._table(3)
        pdf = _dataset_and_profile(
            _raw_table(
                "pdf",
                columns=[{"key": "sales", "label": "Sales", "type": "number"}],
                rows=[{"sales": 1}],
            )
        )
        sheet_id, pdf_id = sheet[0].document_id, pdf[0].document_id
        for name, tables, selected, expected in (
            ("one sheet", (sheet,), (sheet_id,), True),
            ("a sheet and a PDF table", (sheet, pdf), (sheet_id, pdf_id), False),
            ("a sheet and a PDF without tables", (sheet,), (sheet_id, pdf_id), False),
            ("one PDF", (pdf,), (pdf_id,), False),
        ):
            with self.subTest(name):
                requirements = _requirements().model_copy(
                    update={"selected_document_ids": selected}
                )
                self.assertIs(
                    open_sheet_is_the_source(
                        requirements,
                        *self._evidence_and_profiles(tables),
                    ),
                    expected,
                )

    def test_a_sheet_with_many_tables_sends_the_largest_ones(self) -> None:
        tables = [self._table(rows) for rows in range(1, 41)]
        evidence, profiles = self._evidence_and_profiles(tables)
        # Only this small table matches the question by name.
        match, _profile = tables[2]

        selection = select_preparation_evidence(
            requirements=_requirements().model_copy(
                update={"selected_document_ids": (match.document_id,)}
            ),
            assessment=_assessment(match),
            evidence=evidence,
            profiles=profiles,
        )

        self.assertEqual(
            [item.dataset.row_count for item in selection.datasets],
            [3, *range(40, 11, -1)],
        )

    async def _plan(self, *replies: dict[str, Any]):
        """Plan with a model that gives these replies; return what it was asked."""

        asked: list[dict[str, Any]] = []

        class Model:
            async def ainvoke(self, messages: Any, **_settings: object) -> object:
                asked.append(json.loads(messages[-1].content))
                return replies[len(asked) - 1]

        context = _context()
        result = await AnalysisPlanningService(
            repository=_PlanningRepository(),
            state_machine=object(),
            context_builder=_ContextBuilder(context),
            planner=TypedAnalysisPlanner(Model()),
        ).create_plan(
            run=_run(context),
            dataset_handles=(),
            requirements=context.requirements,
            profiles=object(),
            normalization=object(),
        )
        return result, asked

    async def test_the_user_hears_what_is_missing(self) -> None:
        result, asked = await self._plan(
            {"cannot_answer": "The sheet has no salaries."},
            {"cannot_answer": "The sheet has no\n column with salaries."},
        )

        reason = "The sheet has no column with salaries."
        self.assertEqual(result.outcome, PlanningOutcome.CLARIFICATION_REQUIRED)
        self.assertEqual(result.clarification, reason)
        self.assertEqual(
            [(item.code, item.message) for item in result.warnings],
            [("planner_cannot_answer", reason)],
        )
        self.assertEqual(len(asked), 2)

    async def test_the_planner_takes_a_second_look_before_it_gives_up(self) -> None:
        # Real Gemini said this about a sheet with a "Sales" column.
        result, asked = await self._plan(
            {"cannot_answer": "The data lacks a revenue column."},
            _proposal().model_dump(mode="json"),
        )

        self.assertEqual(result.outcome, PlanningOutcome.PLAN_READY)
        self.assertEqual(result.warnings, ())
        (again,) = asked[1]["validation_errors"]
        self.assertIn("The columns are: Company, Revenue", again["message"])

    async def test_a_fixed_amount_per_group_counts_once(self) -> None:
        """Real Gemini took a rent per region off every row of that region."""

        template = _proposal(with_write=False).model_dump(mode="json")
        company, revenue = template["steps"][0]["expected_schema"]
        amount = {key: revenue[key] for key in ("data_type", "unit")}

        def calculate(source: str, operator: str, right: dict) -> dict[str, Any]:
            return {
                "kind": "derive_column",
                "step_id": f"{operator}_{source}",
                "executor": "native",
                "output_column": {**revenue, "key": "net", "label": "Net"},
                "expression": {
                    "kind": "binary",
                    "operator": operator,
                    "left": {"kind": "column_ref", "column_key": source},
                    "right": right,
                },
            }

        def add_up(source: str) -> dict[str, Any]:
            output = {**revenue, "key": f"total_{source}", "label": "Total"}
            metric = {
                "input_column_key": source,
                "function": "sum",
                "output_column": output,
            }
            return {
                "kind": "aggregate",
                "step_id": "add_up",
                "executor": "native",
                "group_by": [company["key"]],
                "metrics": [metric],
            }

        def plan(first: dict[str, Any], then: dict[str, Any]) -> dict[str, Any]:
            first |= {"input_alias": "input_1", "output_alias": "first"}
            then |= {"input_alias": "first", "output_alias": "then"}
            columns = [company, revenue]
            for step in (first, then):
                if step["kind"] == "aggregate":
                    columns = [company, step["metrics"][0]["output_column"]]
                else:
                    columns = [*columns, step["output_column"]]
                step["expected_schema"] = columns
            return {**template, "steps": [first, then]}

        rent = {"kind": "literal", "value": 100, **amount}
        discounted = {
            "kind": "binary",
            "operator": "subtract",
            "left": {"kind": "literal", "value": 1, "data_type": "number"},
            "right": {"kind": "literal", "value": 0.1, "data_type": "number"},
        }
        every_row = plan(
            calculate(revenue["key"], "subtract", rent),
            add_up("net"),
        )
        once = plan(
            add_up(revenue["key"]),
            calculate(f"total_{revenue['key']}", "subtract", rent),
        )
        discount = plan(
            calculate(revenue["key"], "multiply", discounted),
            add_up("net"),
        )

        note = ["fixed_amount_per_row"]
        for name, replies, first_step, notes in (
            ("the planner corrects it", (every_row, once), "aggregate", []),
            ("it means every row", (every_row, every_row), "derive_column", note),
            ("it is only wrong later", ({}, every_row), "derive_column", note),
            ("the total comes first", (once,), "aggregate", []),
            ("a discount is no amount", (discount,), "derive_column", []),
        ):
            with self.subTest(name):
                result, asked = await self._plan(*replies)

                self.assertEqual(result.outcome, PlanningOutcome.PLAN_READY)
                self.assertEqual(result.plan.steps[0].kind, first_step)
                self.assertEqual([item.code for item in result.warnings], notes)
                self.assertEqual(len(asked), len(replies))

    async def test_a_calculated_column_may_hold_blanks(self) -> None:
        # Gemini often says that it won't, and one empty cell is enough to be wrong.
        # That made the plan for "profit margin per region" fail twice.
        plan = _proposal(with_write=False).model_dump(mode="json")
        company, revenue = plan["steps"][0]["expected_schema"]
        total = {**revenue, "key": "total", "label": "Total", "nullable": False}
        share = {
            "key": "share",
            "label": "Share",
            "data_type": "number",
            "nullable": False,
        }
        plan["steps"] = [
            {
                "kind": "aggregate",
                "step_id": "totals",
                "executor": "native",
                "input_alias": "input_1",
                "output_alias": "totals",
                "group_by": [company["key"]],
                "metrics": [
                    {
                        "input_column_key": revenue["key"],
                        "function": "sum",
                        "output_column": total,
                    }
                ],
                "expected_schema": [company, total],
            },
            {
                "kind": "derive_column",
                "step_id": "shares",
                "executor": "native",
                "input_alias": "totals",
                "output_alias": "shares",
                "output_column": share,
                "expression": {
                    "kind": "binary",
                    "operator": "safe_divide",
                    "left": {"kind": "column_ref", "column_key": "total"},
                    "right": {"kind": "column_ref", "column_key": "total"},
                    "zero_division": "null",
                },
                "expected_schema": [company, total, share],
            },
        ]

        result, asked = await self._plan(plan)

        self.assertEqual(result.outcome, PlanningOutcome.PLAN_READY)
        self.assertEqual(len(asked), 1)
        for column in result.plan.steps[-1].expected_schema:
            self.assertTrue(column.nullable, column.key)


# --------------------------------------------------------------------------- P8


class SuggestedWriteTests(unittest.TestCase):
    """P8: a write that the model added by itself made the whole answer fail."""

    def _checked(self, mode: AnalysisMode, **changes: Any):
        context = _context(mode=mode)
        draft = _service_draft(context, _proposal().model_copy(update=changes))
        report = AnalysisPlanValidator().validate(draft=draft, context=context)
        self.assertTrue(report.valid, report.errors)
        return draft

    def test_ask_and_analyse_mode_keep_the_answer_without_the_write(self) -> None:
        for mode in (AnalysisMode.ASK, AnalysisMode.ANALYSE):
            with self.subTest(mode.value):
                draft = self._checked(mode)

                self.assertEqual([step.kind for step in draft.steps], ["filter_rows"])
                self.assertEqual(draft.write_intents, ())
                # More than two of these would make the plan wait for approval.
                self.assertEqual(draft.assumptions, ())

    def test_a_file_is_saved_in_analyse_mode_but_not_in_ask_mode(self) -> None:
        file = ArtifactWriteIntent(
            intent_id="save_result",
            input_alias="filtered_revenue",
            artifact_kind="dataset",
            filename_hint="result.csv",
        )

        kept = self._checked(AnalysisMode.ANALYSE, write_intents=(file,))
        dropped = self._checked(AnalysisMode.ASK, write_intents=(file,))

        self.assertEqual(kept.write_intents, (file,))
        self.assertEqual(dropped.write_intents, ())

    def test_edit_mode_keeps_the_write(self) -> None:
        self.assertEqual(len(self._checked(AnalysisMode.EDIT).write_intents), 1)


# --------------------------------------------------------------------------- P9


class RepeatedRowTests(unittest.TestCase):
    """P9: rows of a sheet were left out, so totals were too low."""

    def test_only_rows_without_data_are_left_out(self) -> None:
        sold = [("Laptop", "North", 100)] * 20 + [("Note 10", "South", 50)] * 2
        # A range that the user picked can hold these three as well.
        gap = (None, None, None)
        header = ("Product", "Region", "Sales")
        note = ("Note: prices in USD", None, None)
        rows = [*sold[:10], gap, header, *sold[10:], note]

        loaded = _as_the_engine_reads_it(
            product=("string", [row[0] for row in rows]),
            region=("string", [row[1] for row in rows]),
            sales=("string", [row[2] for row in rows]),
        )

        self.assertEqual(
            list(zip(loaded["product"], loaded["region"], loaded["sales"])),
            sold,
        )

    def test_a_row_with_a_number_is_never_taken_for_a_header(self) -> None:
        loaded = _as_the_engine_reads_it(
            region=("string", ["North", "Region", "South"]),
            product=("string", ["Phone", "Product", "Tablet"]),
            sales=("number", [100, 70, 50]),
        )

        self.assertEqual(loaded["sales"], [100, 70, 50])

    def test_an_empty_cell_in_a_single_column_is_a_missing_value(self) -> None:
        loaded = _as_the_engine_reads_it(sales=("number", [100, None, 50]))

        self.assertEqual(loaded["sales"], [100, None, 50])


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


class _SometimesBusyModel:
    """Refuse the calls that the question says are refused, and answer the others."""

    def __init__(self) -> None:
        self._refused: Counter[str] = Counter()
        self.questions: list[str] = []

    def __call__(self, question: dict[str, Any]) -> dict[str, Any] | int:
        self.questions.append(json.dumps(question, ensure_ascii=False))
        planning = "planning_context" in question
        prompt = (
            question["planning_context"]["prompt"]
            if planning
            else question.get("user_request", "")
        )
        busy = (
            "with a busy planner" in prompt
            if planning
            else "with a busy first step" in prompt
        )
        # The service refuses three calls, and then it works again.
        if planning and "with a slow start" in prompt:
            self._refused[prompt] += 1
            busy = self._refused[prompt] <= 3
        return 429 if busy else _well_behaved_model(question)


def _well_behaved_model(question: dict[str, Any]) -> dict[str, Any]:
    """Reply the way a good model does at each of the agent's AI steps."""

    if "planning_context" in question:
        return _plan_for(question["planning_context"])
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
    metric = "Salary" if "salary" in question["user_request"] else "Sales"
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
                ("metric", metric, "number"),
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


def _plan_for(context: dict[str, Any]) -> dict[str, Any]:
    if "salary" in context["prompt"]:
        return {"cannot_answer": "The sheet has no column with salaries."}
    unsure = "estimate" in context["prompt"]
    sheet = context["input_datasets"][0]
    for word, part in _PARTS_OF_A_DATE.items():
        if word in context["prompt"]:
            return _plan_by_time(sheet, part)
    if "everything" in context["prompt"]:
        return _plan_with_steps(
            {
                "kind": "select_columns",
                "column_keys": [item["key"] for item in sheet["columns"]],
                "expected_schema": sheet["columns"],
            },
            sheet=sheet,
        )
    (guard,) = context["workbook_guards"]
    by_label = {item["label"]: item for item in sheet["columns"]}
    if "highest" in context["prompt"]:
        per_region = "per Region" in context["prompt"]
        return _plan_with_steps(
            {
                "kind": "top_rows",
                "order_by": [
                    {"column_key": by_label["Sales"]["key"], "direction": "descending"}
                ],
                "limit": 1 if per_region else 2,
                "group_by": [by_label["Region"]["key"]] if per_region else [],
                "expected_schema": sheet["columns"],
            },
            sheet=sheet,
        )
    group = next((name for name in by_label if f"per {name}" in context["prompt"]), None)
    region = by_label[group or "Region"]
    # A sheet with a column for each month becomes a list, with the amounts in "Value".
    sales = by_label.get("Sales") or by_label["Value"]
    total = {**sales, "key": "total_sales", "label": "Total sales"}
    if "without the pending ones" in context["prompt"]:
        return _plan_with_steps(
            {
                "kind": "filter_rows",
                "predicate": {
                    "kind": "compare",
                    "operator": "not_equal",
                    "left": {"kind": "column_ref", "column_key": sales["key"]},
                    "right": {
                        "kind": "literal",
                        "value": "pending",
                        "data_type": "string",
                    },
                },
                "expected_schema": sheet["columns"],
            },
            {
                "kind": "aggregate",
                "group_by": [region["key"]],
                "metrics": [
                    {
                        "input_column_key": sales["key"],
                        "function": "sum",
                        "output_column": total,
                    }
                ],
                "expected_schema": [region, total],
            },
            sheet=sheet,
        )
    condition = _condition_for(context, region, sales)
    if condition:
        return {
            "intent": "The rows that the question is about.",
            "assumptions": [],
            "steps": [
                {
                    "kind": "filter_rows",
                    "step_id": "matching_rows",
                    "executor": "native",
                    "input_alias": sheet["alias"],
                    "output_alias": "matching_rows",
                    "predicate": condition,
                    "expected_schema": sheet["columns"],
                    "estimate": {
                        "rows_scanned": sheet["row_count"],
                        "duration_seconds": 1,
                    },
                }
            ],
            "write_intents": [],
            "expected_artifacts": [],
        }
    return {
        "intent": "Total sales for each region.",
        # More than two of these, and the plan has to wait for approval.
        "assumptions": ["One", "Two", "Three"] if unsure else [],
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
        # Real Gemini adds this to about half of its plans, without being asked.
        "write_intents": [
            {
                "kind": "write_workbook",
                "intent_id": "write_result",
                "input_alias": "sales_by_region",
                "target": {
                    "workbook_id": guard["workbook_id"],
                    "worksheet_id": guard["worksheet_id"],
                    "base_workbook_revision": guard["workbook_revision"],
                    "base_snapshot_hash": guard["snapshot_hash"],
                    "source_range_a1": sheet["provenance"][0]["range_a1"],
                    "placement_policy": "adjacent_right",
                    "collision_policy": "create_new_sheet",
                },
            }
        ],
        "expected_artifacts": [],
    }


def _plan_with_steps(
    *steps: dict[str, Any],
    sheet: dict[str, Any],
) -> dict[str, Any]:
    """Return a plan in which each step continues with the result of the last one."""

    aliases = [sheet["alias"], *(f"result_{number}" for number in range(len(steps)))]
    return {
        "intent": "What the question asks for.",
        "assumptions": [],
        "steps": [
            {
                **step,
                "step_id": f"step_{number}",
                "executor": "native",
                "input_alias": aliases[number],
                "output_alias": aliases[number + 1],
                "estimate": {
                    "rows_scanned": sheet["row_count"],
                    "duration_seconds": 1,
                },
            }
            for number, step in enumerate(steps)
        ],
        "write_intents": [],
        "expected_artifacts": [],
    }


# The word in the question, the step that makes the column, and the type of the column.
_PARTS_OF_A_DATE = {
    "monthly": ({"kind": "date_trunc", "granularity": "month"}, "date"),
    "quarter": ({"kind": "date_trunc", "granularity": "quarter"}, "period"),
    "weekday": ({"kind": "date_part", "part": "weekday"}, "integer"),
}


def _plan_by_time(
    sheet: dict[str, Any],
    part: tuple[dict[str, str], str],
) -> dict[str, Any]:
    """Add up the sales per part of the date, as real Gemini does."""

    by_label = {item["label"]: item for item in sheet["columns"]}
    sales = by_label["Sales"]
    step, data_type = part
    day = {
        "kind": "cast",
        "expression": {"kind": "column_ref", "column_key": by_label["Date"]["key"]},
        "target_type": "date",
    }
    when = {"key": "when", "label": "When", "data_type": data_type}
    total = {**sales, "key": "total_sales", "label": "Total sales"}
    estimate = {"rows_scanned": sheet["row_count"], "duration_seconds": 1}
    return {
        "intent": "Total sales over time.",
        "assumptions": [],
        "steps": [
            {
                "kind": "derive_column",
                "step_id": "add_when",
                "executor": "native",
                "input_alias": sheet["alias"],
                "output_alias": "with_when",
                "expression": {**step, "expression": day},
                "output_column": when,
                "expected_schema": [*sheet["columns"], when],
                "estimate": estimate,
            },
            {
                "kind": "aggregate",
                "step_id": "total_by_when",
                "executor": "native",
                "input_alias": "with_when",
                "output_alias": "sales_over_time",
                "group_by": ["when"],
                "metrics": [
                    {
                        "input_column_key": sales["key"],
                        "function": "sum",
                        "output_column": total,
                    }
                ],
                "expected_schema": [when, total],
                "estimate": estimate,
            },
        ],
        "write_intents": [],
        "expected_artifacts": [],
    }


def _condition_for(
    context: dict[str, Any],
    region: dict[str, Any],
    sales: dict[str, Any],
) -> dict[str, Any] | None:
    prompt = context["prompt"]
    if "in February" in prompt or "in the last month" in prompt:
        (summary,) = context["dataset_summaries"]
        months = {item["label"]: item for item in summary["columns"]}["Month"]
        # A model can only look for a month the way it has seen it.
        month = next(
            (
                example
                for example in months["example_values"]
                if "February" in prompt
                and ("Feb" in example or example.endswith("-02"))
            ),
            months.get("latest"),
        )
        return {
            "kind": "compare",
            "operator": "equal",
            "left": {"kind": "column_ref", "column_key": months["key"]},
            "right": {"kind": "literal", "value": month, "data_type": "period"},
        }
    if "missing values" in prompt:
        return {
            "kind": "null_check",
            "operator": "is_null",
            "expression": {"kind": "column_ref", "column_key": sales["key"]},
        }
    if "Centre region" in prompt:
        return {
            "kind": "compare",
            "operator": "equal",
            "left": {"kind": "column_ref", "column_key": region["key"]},
            "right": {
                "kind": "literal",
                "value": "Centre",
                "data_type": "string",
            },
        }
    return None


# Someone typed a word where the others are dates, amounts, or yes and no.
_ODD_CELLS = (
    ("Date", "Order", "Zip", "Region", "Room", "Paid", "Sales"),
    (45658, "12345678901234567890", "02104", "North", 10, "Yes", 100),
    (45659, "12345678901234567891", "10001", "South", 2, "No", 50),
    ("TBD", "12345678901234567892", "02104", "North", "14a", "Maybe", 30),
    (45661, "12345678901234567893", "60601", "South", 10, "Yes", 20),
)
_PENDING = (
    ("Region", "Sales"),
    ("North", 100),
    ("South", 50),
    ("North", "pending"),
    ("South", 20),
)

_ORDERS = (
    ("Order ID", "Phone", "Email", "Region", "Sales"),
    ("A-17", "+49 170 1234567", "ana@example.com", "North", 500),
    ("B-4", "+1 (555) 123-4567", "bo@example.com", "South", 300),
    ("C-9", "0170/7654321", "cy@example.com", "East", 300),
    ("D-2", None, None, "West", 100),
)

_QUESTIONS = {
    "words and currencies": Question(
        "Show sales by region",
        (
            ("Region", "Sales"),
            ("North", "5 million"),
            ("South", "€200"),
            # This cell shows $100.
            ("North", (100, "$#,##0")),
            ("South", 50),
        ),
    ),
    "European numbers": Question(
        "Show sales by region",
        (
            ("Region", "Sales"),
            ("North", "1.200"),
            ("South", "1.300,50"),
            ("North", "950"),
        ),
    ),
    "the 2 highest": Question("Show the 2 highest sales", _ORDERS),
    "highest per region": Question("Show the highest sale per Region", _ORDERS),
    "odd cells elsewhere": Question(
        "Show sales by region",
        _ODD_CELLS,
        date_columns=("Date",),
    ),
    "odd cells in a list": Question(
        "Show everything",
        _ODD_CELLS,
        date_columns=("Date",),
    ),
    "per room": Question(
        "Show the sales per Room",
        _ODD_CELLS,
        date_columns=("Date",),
    ),
    "monthly with TBD": Question(
        "Show the monthly sales trend",
        _ODD_CELLS,
        date_columns=("Date",),
    ),
    "pending": Question("Show sales by region", _PENDING),
    "without pending": Question(
        "Show sales by region without the pending ones",
        _PENDING,
    ),
    "a column per month": Question(
        "Show sales by region",
        (
            ("Region", "Jan 2025", "Feb 2025", "Mar 2025"),
            ("North", 100, 30, None),
            ("South", 50, "pending", None),
            ("East", 70, 10, None),
        ),
    ),
    "dates": Question("Show sales by region", _SHEET, date_columns=("Date",)),
    "wording": Question(
        "What is the total sales by region please?",
        _SHEET,
        date_columns=("Date",),
    ),
    "asks for a write": Question(
        "Put the total sales by region next to the current table",
        _SHEET,
        date_columns=("Date",),
    ),
    "not in the sheet": Question(
        "What is the average salary by region?",
        _SHEET,
        date_columns=("Date",),
    ),
    "repeated rows": Question(
        "Show sales by region",
        (("Region", "Sales"), ("North", 100), ("North", 100), ("South", 50)),
    ),
    "nothing missing": Question(
        "Find missing values",
        (("Region", "Sales"), ("North", 100), ("South", 50)),
    ),
    "no such region": Question(
        "Show sales in the Centre region",
        (("Region", "Sales"), ("North", 100), ("South", 50)),
    ),
    "monthly": Question(
        "Show the monthly sales trend",
        _SHEET,
        date_columns=("Date",),
    ),
    "per quarter": Question(
        "Show the sales per quarter",
        _SHEET,
        date_columns=("Date",),
    ),
    "per weekday": Question(
        "Show the sales per weekday",
        _SHEET,
        date_columns=("Date",),
    ),
    "dates as text": Question(
        "Show the monthly sales trend",
        (
            ("Date", "Region", "Sales"),
            ("01/05/2025", "North", 100),
            ("02/05/2025", "South", 50),
            ("01/06/2025", "North", 30),
        ),
    ),
    "one month": Question(
        "Show the sales in February 2025",
        (
            ("Month", "Region", "Sales"),
            ("Jan 2025", "North", 100),
            ("Feb 2025", "South", 50),
            ("Feb 2025", "North", 30),
        ),
    ),
    "last month": Question(
        "Show the sales in the last month",
        (
            ("Month", "Region", "Sales"),
            ("May 2025", "North", 90),
            ("Jan 2025", "North", 100),
            ("Feb 2025", "South", 50),
            ("Mar 2025", "North", 30),
            ("Apr 2025", "South", 70),
            ("Jun 2025", "South", 60),
        ),
    ),
    "total row": Question(
        "Show sales by region",
        (("Region", "Sales"), ("North", 100), ("South", 50), ("Total", 150)),
    ),
    "empty row": Question(
        "Show sales by region",
        (
            ("Region", "Sales"),
            ("North", 100),
            ("South", 50),
            (None, None),
            ("North", 130),
        ),
    ),
    "target below": Question(
        "Show sales by region",
        (
            ("Region", "Sales"),
            ("North", 100),
            ("South", 50),
            (None, None),
            ("Target", 500),
        ),
    ),
    "asked once": Question(
        "Show sales by region",
        _SHEET,
        date_columns=("Date",),
        workbook="same-workbook",
    ),
    "asked again": Question(
        "Show sales by region once more",
        _SHEET,
        date_columns=("Date",),
        workbook="same-workbook",
    ),
    "needs approval": Question(
        "Give me an estimate of the sales by region",
        _SHEET,
        date_columns=("Date",),
        approve=True,
    ),
    "busy first step": Question(
        "Show sales by region, with a busy first step",
        _SHEET,
        date_columns=("Date",),
    ),
    "busy for a moment": Question(
        "Show sales by region, with a slow start",
        _SHEET,
        date_columns=("Date",),
    ),
    "busy planner": Question(
        "Show sales by region, with a busy planner",
        _SHEET,
        date_columns=("Date",),
    ),
    "edit mode": Question(
        "Put the total sales by region next to the current table",
        _SHEET,
        mode="edit",
        date_columns=("Date",),
    ),
    "two tables": Question(
        "Show sales by region",
        (
            ("Region", "Sales", None, "Product", "Units"),
            ("North", 100, None, "Laptop", 3),
            ("South", 140, None, "Phone", 5),
            ("North", 130, None, "Tablet", 2),
        ),
    ),
    "loose cells": Question(
        "Show sales by region",
        (
            ("Region", "Sales", None, None, None, None),
            ("North", 100, None, None, "Target", 500),
            ("South", 140, None, None, "Reached", "#DIV/0!"),
            ("East", 90, None, None, "Last year", 300),
            ("West", 60, None, None, "Growth", 12),
            ("North", 130, None, None, None, None),
        ),
    ),
}


class WholeAnswerPathTests(unittest.TestCase):
    """The page's request, the real backend and MongoDB, and the finished table."""

    answers: dict[str, dict[str, Any]]
    model: _SometimesBusyModel

    @classmethod
    def setUpClass(cls) -> None:
        cls.model = _SometimesBusyModel()
        cls.answers = ask_the_backend(
            _QUESTIONS,
            cls.model,
            ANALYSIS_AI_BUSY_WAIT_SECONDS="2",
        )

    def _assert_right_totals(self, name: str) -> None:
        names, *rows = _QUESTIONS[name].sheet
        region, sales = names.index("Region"), names.index("Sales")
        expected = Counter()
        for row in rows:
            if row[region] is not None:
                expected[row[region]] += row[sales] or 0

        self.assertEqual(
            rows_of(self.answers[name]),
            [[name, expected[name]] for name in sorted(expected)],
        )

    def test_every_answer_has_a_sentence(self) -> None:
        """P21: every answer was only a table."""

        south, north = "South has the highest", "North has the highest"
        same_sheet = (
            "dates",
            "wording",
            "asks for a write",
            "needs approval",
            "busy first step",
            "busy for a moment",
            "edit mode",
            "asked once",
            # The same calculation as the one before it, so it wasn't done again.
            "asked again",
        )
        for name, sentence in {
            **dict.fromkeys(same_sheet, f"{south} total sales: 4,300."),
            "European numbers": f"{north} total sales: 2,150.",
            "odd cells elsewhere": f"{north} total sales: 130.",
            "pending": f"{north} total sales: 100.",
            "without pending": f"{north} total sales: 100.",
            "total row": f"{north} total sales: 100.",
            "target below": f"{north} total sales: 100.",
            "a column per month": f"{north} total sales: 130.",
            "repeated rows": f"{north} total sales: 200.",
            "empty row": f"{north} total sales: 230.",
            "two tables": f"{north} total sales: 230.",
            "loose cells": f"{north} total sales: 230.",
            "per room": "Room 10 has the highest total sales: 120.",
            "monthly": "The month of Jan 1, 2025 has the highest total sales: 5,200.5.",
            "per quarter": "Total sales for 2025 Q1: 11,700.75.",
            "per weekday": "When 6 (1 = Monday) has the highest total sales: 5,600.",
            "the 2 highest": "The top 2 by sales: A-17 (500) and B-4 (300).",
            "highest per region": "A-17 has the highest sales: 500.",
            "one month": "2 of 3 rows match this question.",
            "last month": "1 of 6 rows matches this question.",
            "odd cells in a list": "The table has 4 rows.",
            # A note says that there are no rows, and why.
            "nothing missing": "",
            "no such region": "",
            # Nobody knows if €200 is more than $100, so nothing is the highest here.
            "words and currencies": "",
        }.items():
            with self.subTest(name):
                self.assertEqual(
                    sentence_of(self.answers[name]["result"]["preview"]),
                    sentence,
                )

    def test_a_sheet_with_a_date_column(self) -> None:
        """P2 to P6, and P8: the plan also suggests a write in Ask mode."""

        self._assert_right_totals("dates")
        self.assertEqual(notes_of(self.answers["dates"]), {})

    def test_normal_wording(self) -> None:
        """P7: "total sales" and "region please" aren't columns."""

        self._assert_right_totals("wording")

    def test_loose_cells_next_to_the_table(self) -> None:
        """P7 and P32: they don't change the answer, not even with an error in them."""

        self._assert_right_totals("loose cells")
        self.assertEqual(notes_of(self.answers["loose cells"]), {})

    def test_a_sheet_with_two_tables(self) -> None:
        """P7: the planner gets both tables, and that isn't an error."""

        self._assert_right_totals("two tables")

    def test_odd_cells_that_the_question_doesnt_need(self) -> None:
        """P32: each of them stopped the answer, also in a column that isn't used."""

        self._assert_right_totals("odd cells elsewhere")
        self.assertEqual(notes_of(self.answers["odd cells elsewhere"]), {})

    def test_a_list_shows_what_the_user_wrote(self) -> None:
        """P32: 02104 lost its zero, a long ID its last digits, and "Maybe" was "No"."""

        self.assertEqual(
            rows_of(self.answers["odd cells in a list"]),
            [
                [date, order, zip_code, region, str(room), paid, sales]
                for (_, order, zip_code, region, room, paid, sales), date in zip(
                    _ODD_CELLS[1:],
                    ("2025-01-01", "2025-01-02", "TBD", "2025-01-04"),
                    strict=True,
                )
            ],
        )
        self.assertEqual(notes_of(self.answers["odd cells in a list"]), {})

    def test_a_group_keeps_its_name(self) -> None:
        """P32: room 14a is a room too, and room 2 still comes before room 10."""

        self.assertEqual(
            rows_of(self.answers["per room"]),
            [["2", 50], ["10", 120], ["14a", 30]],
        )

    def test_the_user_hears_which_cell_didnt_count(self) -> None:
        """P32: the answer used to be "Something went wrong while reading your data"."""

        for name, rows, note in (
            (
                "pending",
                [["North", 100], ["South", 70]],
                '"pending" in B4 isn\'t a number, so it counts as an empty cell.',
            ),
            (
                "monthly with TBD",
                [["2025-01-01", 170], [None, 30]],
                '"TBD" in A4 isn\'t a date, so it counts as an empty cell.',
            ),
            (
                "a column per month",
                [["East", 80], ["North", 130], ["South", 50]],
                '"pending" in C3 isn\'t a number, so it counts as an empty cell.',
            ),
        ):
            with self.subTest(name):
                self.assertEqual(rows_of(self.answers[name]), rows)
                self.assertEqual(notes_of(self.answers[name]), {"odd_cells": note})

    def test_words_and_currencies(self) -> None:
        """P35: "5 million" counted as 5, and nobody heard about the euros."""

        answer = self.answers["words and currencies"]

        self.assertEqual(rows_of(answer), [["North", 5_000_100], ["South", 250]])
        self.assertEqual(
            notes_of(answer),
            {
                "mixed_units": '"Sales" has different currencies, such as "€200" and '
                '"$100" in B4. Nothing was converted, so they count as 200 and 100.'
            },
        )

    def test_numbers_with_a_decimal_comma(self) -> None:
        """P36: 1.200 counted as 1.2."""

        answer = self.answers["European numbers"]

        self.assertEqual(rows_of(answer), [["North", 2150], ["South", 1300.5]])
        self.assertEqual(notes_of(answer), {})

    def test_only_the_rows_that_the_question_asks_for(self) -> None:
        """P37 and P38: it showed every row, with "[redacted]" for the first columns."""

        orders = [list(row) for row in _ORDERS[1:]]
        answer = self.answers["the 2 highest"]

        self.assertEqual(rows_of(answer), orders[:2])
        self.assertEqual(
            notes_of(answer),
            {
                "tied_rows": '1 more row has the same "Sales" as number 2 and was '
                "left out."
            },
        )
        self.assertEqual(
            rows_of(self.answers["highest per region"]),
            [orders[row] for row in (2, 0, 1, 3)],
        )

    def test_the_ai_never_gets_phone_numbers_and_emails(self) -> None:
        """P38: only the user sees them, because they are the user's own."""

        seen = [text for text in self.model.questions if "highest" in text]

        self.assertTrue(seen)
        for text in seen:
            for private in ("1234567", "123-4567", "7654321", "@example.com", "A-17"):
                self.assertNotIn(private, text)

    def test_a_total_without_the_pending_ones(self) -> None:
        """P32: real Gemini leaves the word out first, and then adds up the numbers."""

        self.assertEqual(
            rows_of(self.answers["without pending"]),
            [["North", 100], ["South", 70]],
        )

    def test_a_question_that_the_sheet_cant_answer(self) -> None:
        """P7: the user hears what is missing."""

        answer = self.answers["not in the sheet"]

        self.assertEqual(answer["run"]["outcome"], "clarification_required")
        self.assertEqual(
            notes_of(answer),
            {"planner_cannot_answer": "The sheet has no column with salaries."},
        )

    def test_a_total_row_does_not_count_twice(self) -> None:
        """P33: "Total" was listed as a region, with the sales of all regions."""

        answer = self.answers["total row"]

        self.assertEqual(rows_of(answer), [["North", 100], ["South", 50]])
        self.assertEqual(
            notes_of(answer),
            {
                "total_rows_left_out": "The total row in A1:B4 was left out, so that "
                "nothing counts twice."
            },
        )

    def test_rows_below_an_empty_row_count(self) -> None:
        """P34: North was 100, without a word about the other rows."""

        answer = self.answers["empty row"]

        self.assertEqual(rows_of(answer), [["North", 230], ["South", 50]])
        self.assertEqual(notes_of(answer), {})

    def test_the_user_hears_about_rows_that_may_be_missing(self) -> None:
        """P34: "Target 500" could be a sale, so the user has to know."""

        answer = self.answers["target below"]

        self.assertEqual(rows_of(answer), [["North", 100], ["South", 50]])
        self.assertEqual(
            notes_of(answer),
            {
                "rows_below_empty_row": "The rows in A5:B5 come after an empty row, "
                "so they may be missing from this answer."
            },
        )

    def test_date_cells_land_in_the_right_month(self) -> None:
        """P31: the months were in 2095, and some sales in the wrong one."""

        self.assertEqual(
            rows_of(self.answers["monthly"]),
            [
                ["2025-01-01", 5200.5],
                ["2025-02-01", 4700.25],
                ["2025-03-01", 1800],
            ],
        )
        self.assertEqual(notes_of(self.answers["monthly"]), {})

    def test_a_quarter_is_a_label(self) -> None:
        """P31: the first day of the quarter didn't fit, so the plan was refused."""

        self.assertEqual(
            rows_of(self.answers["per quarter"]),
            [["2025 Q1", 11700.75]],
        )

    def test_the_user_can_tell_which_weekday_it_is(self) -> None:
        """P31: Excel counts from Sunday, so a 5 alone would be a Thursday."""

        answer = self.answers["per weekday"]

        self.assertEqual(
            rows_of(answer),
            [[3, 2700.5], [4, 2500], [5, None], [6, 5600], [7, 900.25]],
        )
        self.assertEqual(
            [column["label"] for column in answer["execution"]["result_columns"]],
            ["When (1 = Monday)", "Total sales"],
        )

    def test_the_user_hears_how_an_unclear_date_was_read(self) -> None:
        """P31: 01/05/2025 stayed text, so these sales had no month at all."""

        answer = self.answers["dates as text"]

        self.assertEqual(
            rows_of(answer),
            [["2025-01-01", 130], ["2025-02-01", 50]],
        )
        self.assertEqual(
            notes_of(answer),
            {
                "unclear_dates": "01/05/2025 can mean two days. It was read as "
                "5 January 2025. If that's wrong, write your dates like 2025-05-01."
            },
        )

    def test_a_month_written_in_words(self) -> None:
        """P31: the AI saw "Feb 2025", but the calculation gets 2025-02."""

        self.assertEqual(
            rows_of(self.answers["one month"]),
            [["2025-02", "South", 50], ["2025-02", "North", 30]],
        )

    def test_the_ai_knows_the_last_month(self) -> None:
        """P31: it only sees a few examples, and June isn't one of them."""

        self.assertEqual(
            rows_of(self.answers["last month"]),
            [["2025-06", "South", 60]],
        )

    def test_an_empty_table_is_explained(self) -> None:
        """P18: "No rows" looks like a mistake, also when it is good news."""

        for name, note in (
            ("nothing missing", "No missing values were found."),
            ("no such region", "No rows in your data match this question."),
        ):
            with self.subTest(name):
                self.assertEqual(self.answers[name]["run"]["status"], "succeeded")
                self.assertEqual(rows_of(self.answers[name]), [])
                self.assertEqual(notes_of(self.answers[name]), {"empty_result": note})

    def test_a_question_that_asks_for_a_write_in_ask_mode(self) -> None:
        """P8: the user gets the answer and hears that the sheet didn't change."""

        self._assert_right_totals("asks for a write")
        self.assertEqual(
            notes_of(self.answers["asks for a write"]),
            {
                "sheet_not_changed": "Ask mode doesn't change your sheet, so the "
                "result is only shown here."
            },
        )

    def test_a_busy_first_step_does_not_stop_the_answer(self) -> None:
        """P11: it only makes a guess that the planner checks against the sheet."""

        self._assert_right_totals("busy first step")

    def test_the_agent_waits_while_the_ai_service_is_busy(self) -> None:
        """P11: one short pause is often enough."""

        self._assert_right_totals("busy for a moment")

    def test_the_user_hears_that_the_ai_service_is_busy(self) -> None:
        """P11: it isn't the question that has to change."""

        run = self.answers["busy planner"]["run"]

        self.assertEqual(run["status"], "failed")
        self.assertEqual(
            [(error["code"], error["message"]) for error in run["errors_summary"]],
            [
                (
                    "ai_service_busy",
                    "The AI service is busy right now. Please try again in a minute.",
                )
            ],
        )

    def test_an_approved_plan_is_calculated(self) -> None:
        """P13 and P14: the click was refused, and an approved plan never started."""

        self._assert_right_totals("needs approval")
        run = self.answers["needs approval"]["run"]
        self.assertEqual(run["plan_approval_status"], "approved")
        # Approving doesn't ask the AI again.
        self.assertEqual(run["token_usage_by_stage"]["planning"]["call_count"], 1)

    def test_edit_mode_shows_the_result(self) -> None:
        """P14: nothing can apply a change yet, so the plan ended without a result."""

        self._assert_right_totals("edit mode")
        self.assertEqual(
            notes_of(self.answers["edit mode"]),
            {
                "sheet_not_changed": "Edit mode can't change your sheet yet, so the "
                "result is only shown here."
            },
        )

    def test_a_repeated_question_shows_its_table(self) -> None:
        """P15: it said "Complete, Reused" and showed nothing."""

        first, second = self.answers["asked once"], self.answers["asked again"]

        self._assert_right_totals("asked again")
        self.assertNotEqual(first["run"]["run_id"], second["run"]["run_id"])
        self.assertEqual(
            first["execution"]["execution_id"],
            second["execution"]["execution_id"],
        )

    def test_repeated_rows_all_count(self) -> None:
        """P9: two sales of 100 are 200, not 100."""

        self.assertEqual(
            rows_of(self.answers["repeated rows"]),
            [["North", 200], ["South", 50]],
        )
        self.assertEqual(
            notes_of(self.answers["repeated rows"]),
            {
                "identical_rows": "1 row in A1:B4 is an exact copy of another row. "
                "It is counted unless you ask to leave duplicates out."
            },
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
