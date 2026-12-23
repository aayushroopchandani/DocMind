"""What the agent does when the AI service refuses a call.

This is P11 in docs/known-problems.md. The agent used to go on without the answer and
guess what the question meant, so a busy service looked like a bad question. The calls
here go to a small server on this computer, so they are free.
"""

from __future__ import annotations

import logging
import unittest
from collections.abc import Iterator
from dataclasses import replace
from typing import Any
from unittest.mock import patch

from langchain_core.messages import HumanMessage
from langchain_openai import ChatOpenAI

from config.settings import settings
from scripts.data_analysis_agent import ai_service
from scripts.data_analysis_agent.ai_service import AIServiceError, ask_model
from scripts.data_analysis_agent.analysis.models import (
    AnalysisIssue,
    AnalysisRequest,
    IssueCode,
    IssueStage,
    ai_service_issues,
)
from scripts.data_analysis_agent.analysis.services.requirements import (
    AnalysisRequirementsRunner,
    RequirementsExtractor,
)
from scripts.data_analysis_agent.retrieval.query_generation import (
    build_query_generation_node,
)
from scripts.data_analysis_agent.runtime.planning.planner import (
    JsonPlanner,
    PlannerOutputError,
    TypedAnalysisPlanner,
)
from tests.test_data_analysis_phase8_planning import _context, _proposal
from tests.test_data_analysis_requirements_assessment import _ArtifactCache
from tests.whole_backend import ScriptedModels


class BusyServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        for change in (
            patch.object(ai_service, "_FIRST_PAUSE_SECONDS", 0.02),
            patch.object(
                ai_service,
                "settings",
                replace(settings, analysis_ai_busy_wait_seconds=0.3),
            ),
        ):
            change.start()
            self.addCleanup(change.stop)

    def _service(self, *replies: dict[str, Any] | int) -> ScriptedModels:
        """Start a service that gives these replies, and repeats the last one."""

        remaining: Iterator[dict[str, Any] | int] = iter(replies)
        service = ScriptedModels(lambda _question: next(remaining, replies[-1]))
        self.enterContext(service)
        return service

    def _model(self, service: ScriptedModels) -> ChatOpenAI:
        # Without the client's own retry, so that every call here is one request.
        return ChatOpenAI(
            model="test/model",
            base_url=service.address,
            api_key="test-only",
            max_retries=0,
        )

    async def test_a_busy_service_is_asked_again(self) -> None:
        service = self._service(429, 503, {"answer": 42})
        model = self._model(service)

        reply = await ask_model(lambda: model.ainvoke([HumanMessage("{}")]))

        self.assertEqual(reply.content, '{"answer": 42}')
        self.assertEqual(len(service.requests), 3)

    async def test_the_agent_gives_up_after_a_while(self) -> None:
        service = self._service(429)
        model = self._model(service)

        with self.assertRaises(AIServiceError) as raised:
            await ask_model(lambda: model.ainvoke([HumanMessage("{}")]))

        self.assertGreater(len(service.requests), 2)
        self.assertTrue(raised.exception.retryable)
        self.assertEqual(
            str(raised.exception),
            "The AI service is busy right now. Please try again in a minute.",
        )

    async def test_a_refusal_is_not_repeated(self) -> None:
        """Such as a retired model (P1), a wrong key or an empty balance."""

        for status in (401, 402, 404):
            with self.subTest(status):
                service = self._service(status)
                model = self._model(service)

                with self.assertRaises(AIServiceError) as raised:
                    await ask_model(lambda: model.ainvoke([HumanMessage("{}")]))

                self.assertEqual(len(service.requests), 1)
                self.assertFalse(raised.exception.retryable)
                self.assertIn(str(status), str(raised.exception))

    async def test_an_error_inside_a_normal_reply_counts_too(self) -> None:
        replies = iter((ValueError({"message": "Rate limited", "code": 429}), "yes"))

        async def call() -> str:
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply

        self.assertEqual(await ask_model(call), "yes")

    async def test_an_unusable_reply_is_left_to_the_caller(self) -> None:
        async def call() -> str:
            raise ValueError("not JSON")

        with self.assertRaisesRegex(ValueError, "not JSON"):
            await ask_model(call)

    async def test_the_planner_waits_for_its_plan(self) -> None:
        service = self._service(429, 429, _proposal().model_dump(mode="json"))
        planner = TypedAnalysisPlanner(JsonPlanner(self._model(service)))

        invocation = await planner.propose(_context())

        self.assertEqual(len(invocation.proposal.steps), 1)
        self.assertEqual(invocation.stage_usage.call_count, 1)

    async def test_the_planner_says_that_the_service_is_busy(self) -> None:
        planner = TypedAnalysisPlanner(JsonPlanner(self._model(self._service(429))))

        with self.assertRaises(PlannerOutputError) as raised:
            await planner.propose(_context())

        self.assertEqual(raised.exception.code, "ai_service_busy")
        self.assertIn("busy right now", str(raised.exception))

    async def test_a_guess_is_marked_as_one(self) -> None:
        """The run can only tell the user the real reason if this step passes it on."""

        model = self._model(self._service(429))
        runner = AnalysisRequirementsRunner(
            cache=_ArtifactCache(),
            extractor=RequirementsExtractor(model, model="test/model"),
        )

        outcome = await runner.run(
            AnalysisRequest(
                query="Show revenue by region",
                document_ids=("a" * 64,),
                user_id="user-1",
                chat_id="chat-1",
            )
        )

        self.assertTrue(outcome.artifact.diagnostics.used_fallback)
        self.assertEqual(
            [warning.code for warning in outcome.warnings],
            [IssueCode.AI_SERVICE_BUSY, IssueCode.REQUIREMENTS_EXTRACTION_FALLBACK],
        )

    async def test_a_pdf_is_still_searched_without_the_model(self) -> None:
        search = build_query_generation_node(self._model(self._service(429)))

        queries = await search(
            {
                "query": "What was the revenue in 2024?",
                "user_id": "user-1",
                "document_ids": ["document-1"],
            }
        )

        self.assertTrue(queries["query_generation_fallback"])
        self.assertTrue(
            all("revenue in 2024" in query for query in queries["text_queries"])
        )


class ReportedProblemTests(unittest.TestCase):
    def test_the_real_cause_is_found_behind_other_errors(self) -> None:
        try:
            try:
                raise AIServiceError(429)
            except AIServiceError as cause:
                raise RuntimeError("requirements extraction failed") from cause
        except RuntimeError as error:
            (issue,) = ai_service_issues(error, IssueStage.REQUIREMENTS)

        self.assertIsInstance(issue, AnalysisIssue)
        self.assertEqual(issue.code, IssueCode.AI_SERVICE_BUSY)
        self.assertTrue(issue.retryable)

    def test_other_errors_are_not_blamed_on_the_service(self) -> None:
        self.assertEqual(
            ai_service_issues(ValueError("not JSON"), IssueStage.REQUIREMENTS),
            (),
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
