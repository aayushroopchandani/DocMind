"""P23: a question that builds on the answer before it.

Each question started from zero, so "now only North" had nothing to build on. A run can
now say which answer it follows. Every step that reads the question then gets the
earlier questions of that thread together with the new one.

A question that follows nothing must stay exactly as it was: the same text for the AI,
the same fingerprint, the same instructions.
"""

from __future__ import annotations

import json
import unittest
from collections.abc import Callable
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from apis.analysis_runs import AnalysisRunView
from scripts.data_analysis_agent.analysis.services.requirements.extractor import (
    REQUIREMENTS_FOLLOW_UP_PROMPT,
    REQUIREMENTS_JSON_INSTRUCTIONS,
    REQUIREMENTS_SYSTEM_PROMPT,
    requirements_instructions,
)
from scripts.data_analysis_agent.runtime.execution.results.charts import (
    question_about_the_chart,
)
from scripts.data_analysis_agent.runtime.follow_up import (
    MAX_EARLIER_QUESTION_LENGTH,
    MAX_EARLIER_QUESTIONS,
    earlier_questions,
    is_follow_up,
    question_in_full,
)
from scripts.data_analysis_agent.runtime.models import (
    AnalysisEventType,
    AnalysisMode,
    AnalysisRun,
    AnalysisRunOutcome,
    AnalysisRunPhase,
    AnalysisRunStatus,
    CreateAnalysisRunRequest,
    request_fingerprint,
)
from scripts.data_analysis_agent.runtime.models.events import AnalysisRunEvent
from scripts.data_analysis_agent.runtime.planning.planner import (
    PLANNER_FOLLOW_UP_PROMPT,
    PLANNER_SYSTEM_PROMPT,
    planner_instructions,
)
from scripts.data_analysis_agent.runtime.repositories.runs import (
    AnalysisRunIdempotencyConflictError,
    CreateRunResult,
)
from scripts.data_analysis_agent.runtime.services.run_service import (
    AnalysisRunService,
    InvalidFollowUpError,
)
from scripts.data_analysis_agent.runtime.services.workbook_context import (
    WorkbookContextTooLargeError,
)
from tests.test_data_analysis_answer_path import _plan_with_steps, _well_behaved_model
from tests.test_data_analysis_charts import (
    _SALES,
    _by_month,
    _by_region,
    _rows_from_north,
    _totals,
)
from tests.test_data_analysis_sheet_tables import _read, _rows
from tests.whole_backend import (
    Question,
    ask_the_backend,
    rows_of,
    snapshot_from_the_page,
)


_REGIONS = "Compare sales by region"
_ONLY_NORTH = "now only North"


# ----------------------------------------------------------------------- the rules


class QuestionInFullTests(unittest.TestCase):
    """The one line that every step reads for a follow-up question."""

    def test_a_question_that_follows_nothing_stays_as_it_was_written(self) -> None:
        for question in (_REGIONS, "  two\nlines, kept  ", 'with "quotes"'):
            with self.subTest(question):
                self.assertEqual(question_in_full(question), question)
                self.assertEqual(question_in_full(question, ()), question)
                self.assertFalse(is_follow_up(question))

    def test_a_follow_up_question_comes_with_the_one_before_it(self) -> None:
        full = question_in_full(_ONLY_NORTH, earlier_questions(_REGIONS))

        self.assertEqual(
            full,
            'Earlier question: "Compare sales by region" '
            'Follow-up question: "now only North"',
        )
        self.assertTrue(is_follow_up(full))

    def test_a_thread_is_listed_in_the_order_it_was_asked(self) -> None:
        second = earlier_questions(_REGIONS)
        third = earlier_questions(_ONLY_NORTH, second)

        self.assertEqual(third, (_REGIONS, _ONLY_NORTH))
        self.assertEqual(
            question_in_full("and by month", third),
            'Earlier questions: "Compare sales by region"; "now only North" '
            'Follow-up question: "and by month"',
        )

    def test_it_is_one_line_whatever_the_user_typed(self) -> None:
        """The first AI step puts its question on one line. So does this."""

        full = question_in_full(
            "now  only\n North ",
            earlier_questions("Compare sales\n\tby   region"),
        )

        self.assertEqual(full, question_in_full(_ONLY_NORTH, (_REGIONS,)))
        self.assertEqual(full, " ".join(full.split()))

    def test_only_the_last_five_questions_of_a_thread_are_kept(self) -> None:
        thread: tuple[str, ...] = ()
        for number in range(1, 9):
            thread = earlier_questions(f"question {number}", thread)

        self.assertEqual(MAX_EARLIER_QUESTIONS, 5)
        self.assertEqual(thread, tuple(f"question {number}" for number in range(4, 9)))

    def test_a_very_long_earlier_question_is_cut_and_the_new_one_never(self) -> None:
        long_question = "sales " * 400
        (kept,) = earlier_questions(long_question)

        self.assertEqual(len(kept), MAX_EARLIER_QUESTION_LENGTH + 1)
        self.assertTrue(kept.endswith("…"))
        full = question_in_full(long_question, (kept,))
        self.assertTrue(full.endswith(f'"{long_question.strip()}"'))

    def test_only_what_this_code_wrote_counts_as_a_follow_up(self) -> None:
        for question in (
            "What is a follow-up question?",
            'Earlier question: "a" and nothing else',
            'Follow-up question: "now only North"',
            "Earlier question: a Follow-up question: b",
        ):
            with self.subTest(question):
                self.assertFalse(is_follow_up(question))

    def test_quotes_in_a_question_change_nothing(self) -> None:
        full = question_in_full('only "North"', earlier_questions('Sales of "Pro" items'))

        self.assertTrue(is_follow_up(full))


class InstructionTests(unittest.TestCase):
    """Only a follow-up question gets more instructions than before."""

    def test_any_other_question_gets_exactly_the_instructions_it_had(self) -> None:
        self.assertEqual(planner_instructions(_REGIONS), PLANNER_SYSTEM_PROMPT)
        self.assertEqual(
            requirements_instructions(_REGIONS),
            REQUIREMENTS_SYSTEM_PROMPT + "\n\n" + REQUIREMENTS_JSON_INSTRUCTIONS,
        )
        for text in (PLANNER_SYSTEM_PROMPT, REQUIREMENTS_SYSTEM_PROMPT):
            self.assertNotIn("follow-up", text.lower())

    def test_a_follow_up_question_gets_one_more_paragraph_at_the_end(self) -> None:
        full = question_in_full(_ONLY_NORTH, (_REGIONS,))

        self.assertEqual(
            planner_instructions(full),
            f"{PLANNER_SYSTEM_PROMPT}\n\n{PLANNER_FOLLOW_UP_PROMPT}",
        )
        self.assertEqual(
            requirements_instructions(full),
            f"{REQUIREMENTS_SYSTEM_PROMPT}\n\n{REQUIREMENTS_JSON_INSTRUCTIONS}"
            f"\n\n{REQUIREMENTS_FOLLOW_UP_PROMPT}",
        )

    def test_each_paragraph_names_the_field_that_holds_the_question(self) -> None:
        self.assertTrue(PLANNER_FOLLOW_UP_PROMPT.startswith("planning_context.prompt "))
        self.assertTrue(REQUIREMENTS_FOLLOW_UP_PROMPT.startswith("user_request "))
        for text in (PLANNER_FOLLOW_UP_PROMPT, REQUIREMENTS_FOLLOW_UP_PROMPT):
            self.assertIn('"now only North"', text)
            self.assertIn("complete on its own", text)


class ChartOfAThreadTests(unittest.TestCase):
    """The newest question that talks about a chart decides about it."""

    def test_a_question_that_follows_nothing_decides_alone(self) -> None:
        self.assertEqual(question_about_the_chart(_REGIONS), _REGIONS)

    def test_the_follow_up_keeps_the_chart_that_an_earlier_question_asked_for(
        self,
    ) -> None:
        line = "Show monthly sales as a line chart"

        self.assertEqual(question_about_the_chart(_ONLY_NORTH, (line,)), line)
        self.assertEqual(
            question_about_the_chart("and by week", (_REGIONS, line, _ONLY_NORTH)),
            line,
        )

    def test_the_follow_up_can_ask_for_another_chart(self) -> None:
        pie = "Show sales by region as a pie chart"

        for follow_up in (
            "make it a bar chart",
            "as a line",
            "the same without a chart",
            "as a heat map",
            "show the correlation matrix",
        ):
            with self.subTest(follow_up):
                self.assertEqual(question_about_the_chart(follow_up, (pie,)), follow_up)

    def test_the_newest_of_two_earlier_wishes_counts(self) -> None:
        self.assertEqual(
            question_about_the_chart(
                _ONLY_NORTH,
                ("Show it as a pie chart", "no, as a bar chart"),
            ),
            "no, as a bar chart",
        )

    def test_a_thread_that_never_mentions_a_chart_leaves_it_to_the_planner(self) -> None:
        self.assertEqual(question_about_the_chart(_ONLY_NORTH, (_REGIONS,)), _ONLY_NORTH)


class SheetRowsOfAThreadTests(unittest.TestCase):
    """Why every step gets the whole thread, and not only the last few words."""

    def test_a_subtotal_that_the_first_question_named_stays_for_the_follow_up(
        self,
    ) -> None:
        sheet = (
            ("Item", "2024"),
            ("Cash", 10),
            ("Property", 50),
            ("Total assets", 60),
            ("Loans", 40),
            ("Total liabilities", 40),
        )
        first = "What are the total assets in 2024?"
        follow_up = "and as a share of everything?"

        (alone,) = _read(*sheet, question=follow_up)
        (in_full,) = _read(*sheet, question=question_in_full(follow_up, (first,)))

        # Alone, the follow-up would lose the very row that the thread is about.
        self.assertEqual(_rows(alone), [("Cash", 10), ("Property", 50), ("Loans", 40)])
        self.assertEqual(_rows(in_full), list(sheet[1:]))


# --------------------------------------------------------------------- the request


_PDF = "a" * 64


def _request(prompt: str = _REGIONS, **more: Any) -> CreateAnalysisRunRequest:
    return CreateAnalysisRunRequest.model_validate(
        {
            "request_version": "1",
            "workspace_id": "workspace-1",
            "mode": "ask",
            "prompt": prompt,
            "selected_document_ids": [_PDF],
            **more,
        }
    )


class FollowUpRequestTests(unittest.TestCase):
    def test_the_page_names_the_answer_that_a_question_follows(self) -> None:
        run_id = str(uuid4())

        self.assertIsNone(_request().follows_run_id)
        self.assertEqual(_request(follows_run_id=run_id).follows_run_id, run_id)
        self.assertEqual(
            _request(follows_run_id=f" {run_id.upper()} ").follows_run_id,
            run_id,
        )

    def test_anything_but_the_id_of_a_run_is_refused(self) -> None:
        for value in ("not-a-run", "", 7, "../../etc", ["a"]):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                _request(follows_run_id=value)

    def test_every_other_request_keeps_the_fingerprint_it_had(self) -> None:
        """Calculated with the code from before follow-up questions existed."""

        self.assertEqual(
            request_fingerprint(_request()),
            "8c911efe0ad1e2243598440aef49199a1b6e08ffb3a5844edc6569d3c3de09ec",
        )

    def test_the_same_words_after_another_answer_are_another_request(self) -> None:
        one, other = str(uuid4()), str(uuid4())
        prints = {
            request_fingerprint(_request(_ONLY_NORTH, **more))
            for more in ({}, {"follows_run_id": one}, {"follows_run_id": other})
        }

        self.assertEqual(len(prints), 3)
        self.assertEqual(
            request_fingerprint(_request(_ONLY_NORTH, follows_run_id=one)),
            request_fingerprint(_request(_ONLY_NORTH, follows_run_id=one.upper())),
        )


# ------------------------------------------------------------------------ the run


def _run(**more: Any) -> AnalysisRun:
    now = datetime(2026, 12, 25, tzinfo=timezone.utc)
    return AnalysisRun.model_validate(
        {
            "run_id": str(uuid4()),
            "user_id": "user-1",
            "workspace_id": "workspace-1",
            "chat_id": "chat-1",
            "idempotency_key": str(uuid4()),
            "request_fingerprint": "d" * 64,
            "mode": AnalysisMode.ASK,
            "prompt": _REGIONS,
            "created_at": now,
            "updated_at": now,
            **more,
        }
    )


class FollowUpRunTests(unittest.TestCase):
    def test_a_run_that_follows_nothing_reads_as_before(self) -> None:
        run = _run()

        self.assertEqual((run.follows_run_id, run.earlier_prompts), (None, ()))
        self.assertEqual(run.question_in_full(), _REGIONS)

    def test_a_follow_up_run_gives_every_step_the_whole_thread(self) -> None:
        run = _run(
            prompt=_ONLY_NORTH,
            follows_run_id=str(uuid4()),
            earlier_prompts=[_REGIONS],
        )

        self.assertEqual(run.prompt, _ONLY_NORTH)
        self.assertEqual(
            run.question_in_full(),
            'Earlier question: "Compare sales by region" '
            'Follow-up question: "now only North"',
        )

    def test_a_run_from_before_follow_up_questions_can_still_be_read(self) -> None:
        stored = _run().model_dump(mode="python")
        del stored["follows_run_id"], stored["earlier_prompts"]

        run = AnalysisRun.model_validate(stored)

        self.assertEqual(run.question_in_full(), _REGIONS)
        view = AnalysisRunView.from_run(run)
        self.assertEqual((view.follows_run_id, view.earlier_prompts), (None, ()))

    def test_the_answer_and_its_questions_belong_together(self) -> None:
        for name, more in (
            ("an answer without its question", {"follows_run_id": str(uuid4())}),
            ("questions without an answer", {"earlier_prompts": [_REGIONS]}),
            (
                "an empty question",
                {"follows_run_id": str(uuid4()), "earlier_prompts": [" "]},
            ),
            (
                "more than five",
                {"follows_run_id": str(uuid4()), "earlier_prompts": ["q"] * 6},
            ),
            ("no id of a run", {"follows_run_id": "x", "earlier_prompts": ["q"]}),
        ):
            with self.subTest(name), self.assertRaises(ValidationError):
                _run(**more)

    def test_a_question_cannot_follow_its_own_answer(self) -> None:
        run_id = str(uuid4())

        with self.assertRaises(ValidationError):
            _run(run_id=run_id, follows_run_id=run_id, earlier_prompts=[_REGIONS])

    def test_the_page_gets_the_thread_with_the_run(self) -> None:
        followed = str(uuid4())
        view = AnalysisRunView.from_run(
            _run(prompt=_ONLY_NORTH, follows_run_id=followed, earlier_prompts=[_REGIONS])
        )

        self.assertEqual(
            (view.prompt, view.follows_run_id, view.earlier_prompts),
            (_ONLY_NORTH, followed, (_REGIONS,)),
        )


# ---------------------------------------------------------------- the run service


class _Runs:
    """Stands in for the run store and the state machine: runs kept in memory."""

    def __init__(self) -> None:
        self.runs: dict[str, AnalysisRun] = {}
        self.created_as: dict[str, AnalysisEventType] = {}

    async def get_run(self, *, user_id: str, run_id: str) -> AnalysisRun | None:
        run = self.runs.get(run_id)
        return run if run is not None and run.user_id == user_id else None

    async def get_run_by_idempotency_key(
        self,
        *,
        user_id: str,
        idempotency_key: str,
    ) -> AnalysisRun | None:
        for run in self.runs.values():
            if (run.user_id, run.idempotency_key) == (user_id, idempotency_key):
                return run
        return None

    async def list_events(self, **_request: Any) -> tuple[AnalysisRunEvent, ...]:
        return (self._event(self.runs[_request["run_id"]]),)

    async def create_run(
        self,
        *,
        run: AnalysisRun,
        event_type: AnalysisEventType = AnalysisEventType.RUN_CREATED,
        **_more: Any,
    ) -> CreateRunResult:
        self.runs[run.run_id] = run
        self.created_as[run.run_id] = event_type
        return CreateRunResult(run=run, event=self._event(run), created=True)

    @staticmethod
    def _event(run: AnalysisRun) -> AnalysisRunEvent:
        return AnalysisRunEvent(
            run_id=run.run_id,
            user_id=run.user_id,
            workspace_id=run.workspace_id,
            sequence=1,
            event_type=AnalysisEventType.RUN_CREATED,
        )

    # What a run about a sheet needs on top of that.

    async def expire_abandoned_input_initialization(self, **_request: Any) -> None:
        return None

    async def fail_input_initialization(self, **request: Any) -> Any:
        return SimpleNamespace(
            run=SimpleNamespace(status=AnalysisRunStatus.FAILED),
            error=request["error"],
        )


class FollowUpServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.runs = _Runs()
        self.service = AnalysisRunService(store=self.runs, state_machine=self.runs)

    async def _ask(
        self,
        prompt: str,
        *,
        follows: AnalysisRun | str | None = None,
        user_id: str = "user-1",
        key: str | None = None,
        **more: Any,
    ) -> AnalysisRun:
        if isinstance(follows, AnalysisRun):
            follows = follows.run_id
        created = await self.service.create_run(
            user_id=user_id,
            idempotency_key=key or str(uuid4()),
            request=_request(
                prompt,
                **({"follows_run_id": follows} if follows else {}),
                **more,
            ),
        )
        return created.run

    async def test_a_follow_up_question_keeps_the_question_it_follows(self) -> None:
        first = await self._ask(_REGIONS)
        second = await self._ask(_ONLY_NORTH, follows=first)

        self.assertEqual((first.follows_run_id, first.earlier_prompts), (None, ()))
        self.assertEqual(
            (second.prompt, second.follows_run_id, second.earlier_prompts),
            (_ONLY_NORTH, first.run_id, (_REGIONS,)),
        )
        # The two are separate runs. Nothing of the first one changes.
        self.assertIsNone(second.parent_run_id)
        self.assertEqual(self.runs.runs[first.run_id], first)

    async def test_a_thread_grows_with_every_follow_up(self) -> None:
        run = await self._ask("question 1")
        for number in range(2, 9):
            run = await self._ask(f"question {number}", follows=run)

        self.assertEqual(
            run.earlier_prompts,
            tuple(f"question {number}" for number in range(3, 8)),
        )
        self.assertTrue(run.question_in_full().endswith('"question 8"'))

    async def test_two_follow_ups_to_one_answer_are_two_threads(self) -> None:
        first = await self._ask(_REGIONS)
        north = await self._ask(_ONLY_NORTH, follows=first)
        months = await self._ask("by month instead", follows=first)

        self.assertEqual(north.earlier_prompts, months.earlier_prompts)
        self.assertNotEqual(north.question_in_full(), months.question_in_full())

    async def test_an_answer_that_cannot_be_found_is_refused(self) -> None:
        mine = await self._ask(_REGIONS)
        theirs = await self._ask(_REGIONS, user_id="user-2")
        elsewhere = await self._ask(_REGIONS, workspace_id="workspace-2")

        for name, followed in (
            ("another user's answer", theirs),
            ("an answer in another workspace", elsewhere),
            ("no such answer", str(uuid4())),
        ):
            with self.subTest(name):
                before = len(self.runs.runs)
                with self.assertRaises(InvalidFollowUpError) as refused:
                    await self._ask(_ONLY_NORTH, follows=followed)

                # The same words for each, so they tell nothing about other users.
                self.assertEqual(
                    str(refused.exception),
                    "The answer that this question follows can't be found. "
                    "Ask it as a new question.",
                )
                self.assertEqual(len(self.runs.runs), before)
        self.assertEqual((await self._ask(_ONLY_NORTH, follows=mine)).follows_run_id, mine.run_id)

    async def test_sending_a_follow_up_twice_makes_one_run(self) -> None:
        first = await self._ask(_REGIONS)
        once = await self._ask(_ONLY_NORTH, follows=first, key="the-same-key")
        again = await self._ask(_ONLY_NORTH, follows=first, key="the-same-key")

        self.assertEqual(again, once)

    async def test_the_same_key_cannot_follow_another_answer(self) -> None:
        first = await self._ask(_REGIONS)
        other = await self._ask("Total sales")
        await self._ask(_ONLY_NORTH, follows=first, key="the-same-key")

        for follows in (other, None):
            with self.subTest(follows=follows):
                with self.assertRaises(AnalysisRunIdempotencyConflictError):
                    await self._ask(_ONLY_NORTH, follows=follows, key="the-same-key")

    async def test_trying_a_failed_follow_up_again_keeps_its_thread(self) -> None:
        first = await self._ask(_REGIONS)
        second = await self._ask(_ONLY_NORTH, follows=first)
        now = datetime.now(timezone.utc)
        self.runs.runs[second.run_id] = second.model_copy(
            update={
                "status": AnalysisRunStatus.FAILED,
                "outcome": AnalysisRunOutcome.FAILED,
                "phase": AnalysisRunPhase.PLANNING,
                "completed_at": now,
                "updated_at": now,
            }
        )

        again = (
            await self.service.resume_as_new_run(
                user_id="user-1",
                source_run_id=second.run_id,
                idempotency_key=str(uuid4()),
            )
        ).run

        self.assertEqual(
            (again.prompt, again.follows_run_id, again.earlier_prompts),
            (_ONLY_NORTH, first.run_id, (_REGIONS,)),
        )
        self.assertEqual(again.parent_run_id, second.run_id)
        self.assertEqual(again.question_in_full(), second.question_in_full())

    async def test_the_sheet_is_read_with_the_whole_thread(self) -> None:
        """A row such as "Total assets" stays if the thread names it."""

        asked: list[str] = []

        class Sheets:
            async def resolve(self, *, question: str, **_request: Any) -> Any:
                asked.append(question)
                raise WorkbookContextTooLargeError("stop here")

        self.service = AnalysisRunService(
            store=self.runs,
            state_machine=self.runs,
            workbook_context=Sheets(),
        )
        snapshot = snapshot_from_the_page(Question(_REGIONS, _SALES))
        sheet = {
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
                "used_range": snapshot.range_a1,
                "snapshot_range": snapshot.range_a1,
                "snapshot_hash": "b" * 64,
                "snapshot_artifact_version_id": "version-1",
                "locale": "en-US",
                "timezone": "UTC",
                "captured_at": datetime.now(timezone.utc).isoformat(),
            },
            "selected_document_ids": [],
        }
        first = await self._ask(_REGIONS)

        for prompt, follows in ((_REGIONS, None), (_ONLY_NORTH, first)):
            with self.assertRaises(WorkbookContextTooLargeError):
                await self._ask(prompt, follows=follows, **sheet)

        self.assertEqual(
            asked,
            [_REGIONS, question_in_full(_ONLY_NORTH, (_REGIONS,))],
        )


# ------------------------------------------------------------------ the whole path


_TOTAL = "What are the total sales?"
_LINE = "Show monthly sales as a line chart"
_PIE = "Show sales by region as a pie chart"
_AS_BARS = "make it a bar chart"
_NO_CHART = "the same without a chart"
_BY_MONTH = "and by month"

_WRAPPING = ("step_id", "executor", "input_alias", "output_alias", "estimate")


def _steps_of(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the steps of a plan without what `_plan_with_steps` adds to them."""

    return [
        {key: value for key, value in step.items() if key not in _WRAPPING}
        for step in plan["steps"]
    ]


def _only_north(
    make_plan: Callable[[dict[str, Any]], dict[str, Any]],
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Reply with the same plan, calculated from the rows of North only."""

    def reply(context: dict[str, Any]) -> dict[str, Any]:
        sheet = context["input_datasets"][0]
        plan = make_plan(context)
        return {
            **_plan_with_steps(
                *_steps_of(_rows_from_north(sheet)),
                *_steps_of(plan),
                sheet=sheet,
            ),
            "chart": plan.get("chart"),
        }

    return reply


def _total(context: dict[str, Any]) -> dict[str, Any]:
    return _totals(context["input_datasets"][0])


def _in_full(*thread: str) -> str:
    """Return the question that the steps get for the last one of a thread."""

    *earlier, question = thread
    return question_in_full(question, earlier)


# What the scripted planner replies to each question, as the planner gets it.
_REPLIES: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    _REGIONS: _by_region(),
    _in_full(_REGIONS, _ONLY_NORTH): _only_north(_by_region()),
    _in_full(_REGIONS, _ONLY_NORTH, _BY_MONTH): _only_north(_by_month(None)),
    # The same words after another question ask for something else.
    _TOTAL: _total,
    _in_full(_TOTAL, _ONLY_NORTH): _only_north(_total),
    _LINE: _by_month("line"),
    # The planner forgets the line that the first question asked for.
    _in_full(_LINE, _ONLY_NORTH): _only_north(_by_month("bar")),
    _in_full(_LINE, _NO_CHART): _by_month("line"),
    _PIE: _by_region({"type": "pie", "x": "Region", "y": ["total_sales"]}),
    _in_full(_PIE, _AS_BARS): _by_region(),
}


def _scripted_planner(question: dict[str, Any]) -> dict[str, Any]:
    if "planning_context" not in question:
        return _well_behaved_model(question)
    return _REPLIES[question["planning_context"]["prompt"]](question["planning_context"])


def _about_sales(text: str, *, follows: str | None = None, **more: Any) -> Question:
    return Question(text, _SALES, date_columns=("Date",), follows=follows, **more)


_QUESTIONS = {
    "by region": _about_sales(_REGIONS, workbook="thread"),
    "only north": _about_sales(_ONLY_NORTH, workbook="thread", follows="by region"),
    "north by month": _about_sales(_BY_MONTH, workbook="thread", follows="only north"),
    # Refused: nobody may build on an answer that isn't theirs.
    "someone else": _about_sales(
        _ONLY_NORTH,
        workbook="thread",
        follows="by region",
        user="user-2",
    ),
    "another workspace": _about_sales(
        _ONLY_NORTH,
        workbook="thread",
        follows="by region",
        workspace_id="workspace-2",
    ),
    "no such answer": _about_sales(_ONLY_NORTH, follows=str(uuid4())),
    "not the id of a run": _about_sales(_ONLY_NORTH, follows="not-a-run"),
    "the total": _about_sales(_TOTAL, workbook="other-thread"),
    "the total of north": _about_sales(
        _ONLY_NORTH,
        workbook="other-thread",
        follows="the total",
    ),
    "a line": _about_sales(_LINE, workbook="charts"),
    "a line of north": _about_sales(_ONLY_NORTH, workbook="charts", follows="a line"),
    "no chart after all": _about_sales(_NO_CHART, workbook="charts", follows="a line"),
    "a pie": _about_sales(_PIE, workbook="pie"),
    "bars after a pie": _about_sales(_AS_BARS, workbook="pie", follows="a pie"),
}
_NOT_FOUND = (
    "422, The answer that this question follows can't be found. "
    "Ask it as a new question."
)


class WholeFollowUpPathTests(unittest.TestCase):
    """The page's request, the real backend and MongoDB, and a thread of questions."""

    answers: dict[str, dict[str, Any]]
    sent: list[dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.sent = []
        cls.answers = ask_the_backend(_QUESTIONS, _scripted_planner, sent=cls.sent)

    def _asked(self, field: str) -> dict[str, list[str]]:
        """Return the instructions that the AI got, by the question it was sent."""

        asked: dict[str, list[str]] = {}
        for request in self.sent:
            instructions, content = (
                message["content"] for message in request["messages"][:2]
            )
            question = json.loads(content)
            if field == "user_request" and field in question:
                asked.setdefault(question[field], []).append(instructions)
            if field == "prompt" and "planning_context" in question:
                prompt = question["planning_context"]["prompt"]
                asked.setdefault(prompt, []).append(instructions)
        return asked

    def test_now_only_north_builds_on_the_answer_before_it(self) -> None:
        first, second = self.answers["by region"], self.answers["only north"]

        self.assertEqual(
            dict(map(tuple, rows_of(first))),
            {"North": 2600, "South": 1200, "East": 1600, "West": 1100},
        )
        self.assertEqual(rows_of(second), [["North", 2600]])
        # The run keeps the user's own words, and says what it follows.
        self.assertEqual(
            (
                second["run"]["prompt"],
                second["run"]["follows_run_id"],
                second["run"]["earlier_prompts"],
            ),
            (_ONLY_NORTH, first["run"]["run_id"], [_REGIONS]),
        )
        self.assertEqual(
            (first["run"]["follows_run_id"], first["run"]["earlier_prompts"]),
            (None, []),
        )

    def test_a_follow_up_to_a_follow_up_keeps_what_both_asked_for(self) -> None:
        third = self.answers["north by month"]

        self.assertEqual(
            rows_of(third),
            [["2025-01-01", 1200], ["2025-02-01", 900], ["2025-05-01", 500]],
        )
        self.assertEqual(third["run"]["earlier_prompts"], [_REGIONS, _ONLY_NORTH])
        self.assertEqual(
            third["run"]["follows_run_id"],
            self.answers["only north"]["run"]["run_id"],
        )

    def test_the_same_words_after_another_answer_mean_something_else(self) -> None:
        """Also for what is remembered about a question: it is kept per thread."""

        self.assertEqual(rows_of(self.answers["the total"]), [[6500]])
        self.assertEqual(rows_of(self.answers["the total of north"]), [[2600]])
        self.assertEqual(rows_of(self.answers["only north"]), [["North", 2600]])
        first_step = self._asked("user_request")
        self.assertEqual(
            sorted(question for question in first_step if _ONLY_NORTH in question),
            sorted(
                [
                    _in_full(_REGIONS, _ONLY_NORTH),
                    _in_full(_REGIONS, _ONLY_NORTH, _BY_MONTH),
                    _in_full(_TOTAL, _ONLY_NORTH),
                    _in_full(_LINE, _ONLY_NORTH),
                ]
            ),
        )

    def test_both_ai_steps_get_the_whole_thread(self) -> None:
        full = _in_full(_REGIONS, _ONLY_NORTH)

        self.assertEqual(
            self._asked("user_request")[full],
            [
                f"{REQUIREMENTS_SYSTEM_PROMPT}\n\n{REQUIREMENTS_JSON_INSTRUCTIONS}"
                f"\n\n{REQUIREMENTS_FOLLOW_UP_PROMPT}"
            ],
        )
        self.assertEqual(
            self._asked("prompt")[full],
            [f"{PLANNER_SYSTEM_PROMPT}\n\n{PLANNER_FOLLOW_UP_PROMPT}"],
        )
        # Never only the last few words.
        self.assertNotIn(_ONLY_NORTH, self._asked("user_request"))
        self.assertNotIn(_ONLY_NORTH, self._asked("prompt"))

    def test_a_question_that_follows_nothing_is_sent_as_before(self) -> None:
        for question in (_REGIONS, _TOTAL, _LINE, _PIE):
            with self.subTest(question):
                self.assertEqual(
                    self._asked("user_request")[question],
                    [f"{REQUIREMENTS_SYSTEM_PROMPT}\n\n{REQUIREMENTS_JSON_INSTRUCTIONS}"],
                )
                self.assertEqual(
                    self._asked("prompt")[question],
                    [PLANNER_SYSTEM_PROMPT],
                )

    def test_nobody_builds_on_an_answer_that_is_not_theirs(self) -> None:
        for name in ("someone else", "another workspace", "no such answer"):
            with self.subTest(name):
                self.assertEqual(self.answers[name], {"refused": _NOT_FOUND})
        self.assertTrue(
            self.answers["not the id of a run"]["refused"].startswith("422, "),
            self.answers["not the id of a run"],
        )

    def test_the_follow_up_keeps_the_line_that_the_first_question_asked_for(self) -> None:
        chart = self.answers["a line of north"]["chart"]["chart"]

        self.assertEqual(rows_of(self.answers["a line of north"])[0], ["2025-01-01", 1200])
        self.assertEqual((chart["type"], chart["title"]), ("line", "Total sales by month"))
        self.assertEqual(
            {point["x"]: point["values"] for point in chart["points"]},
            {
                "2025-01": [1200],
                "2025-02": [900],
                # Nothing was sold by North in March and April: a gap, not a zero.
                "2025-03": [None],
                "2025-04": [None],
                "2025-05": [500],
            },
        )

    def test_the_follow_up_can_take_the_chart_away(self) -> None:
        answer = self.answers["no chart after all"]

        self.assertEqual(len(rows_of(answer)), 4)
        self.assertEqual(
            (answer["chart"]["chart"], answer["chart"]["reason"]),
            (None, None),
        )

    def test_the_follow_up_can_ask_for_bars_after_a_pie(self) -> None:
        pie, bars = self.answers["a pie"]["chart"], self.answers["bars after a pie"]["chart"]

        self.assertEqual((pie["chart"]["type"], pie["reason"]), ("pie", None))
        self.assertEqual((bars["chart"]["type"], bars["reason"]), ("bar", None))
        # The same four regions and totals, first as parts of a whole.
        self.assertEqual(
            sorted((point["x"], *point["values"]) for point in pie["chart"]["points"]),
            sorted((point["x"], *point["values"]) for point in bars["chart"]["points"]),
        )

    def test_a_follow_up_is_calculated_again_from_the_sheet(self) -> None:
        """It never reads the earlier result, so that one can be gone by then."""

        first, second = self.answers["by region"], self.answers["only north"]

        self.assertNotEqual(
            first["execution"]["execution_id"],
            second["execution"]["execution_id"],
        )
        self.assertEqual(second["execution"]["metrics"]["input_rows"], 8)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
