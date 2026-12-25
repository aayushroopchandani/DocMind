from __future__ import annotations

import json
import os
from functools import lru_cache
from typing import Any, Protocol

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import ValidationError

from config.settings import settings
from scripts.data_analysis_agent.ai_service import ask_model
from scripts.data_analysis_agent.runtime.follow_up import for_a_follow_up
from scripts.data_analysis_agent.runtime.observability import measure_llm_call

from ...models.requirements import (
    REQUIREMENTS_PROMPT_VERSION,
    RequirementsExtraction,
)
from ...models.request import AnalysisRequest


REQUIREMENTS_SYSTEM_PROMPT = """You extract a data-analysis request into a strict
structured schema. Return analytical intent, independently assessable requirements,
groupings, expected granularity, join need, evidence modality, and whether every
selected document must be covered.

Extract only evidence that must already exist in the selected input sources. Do not
treat requested outputs, derived columns, formulas, models, confidence statistics,
charts, provenance formatting, or destination ranges as source requirements. For
example, in "derive Profit = Revenue - Cost", Revenue and Cost are source metrics but
Profit is an output. Use kind "target" for a prediction target and do not assume that
it is numeric.

Preserve every explicit source metric, entity, period, dimension, filter, unit, and
constraint. Mark a requirement optional when the user says "if/when available".
Never invent an entity, period, unit, metric, or filter. Closely related financial
concepts are not aliases: revenue is not income, earnings, profit, or cash flow.
Aliases must be strictly equivalent (for example, earnings per share and EPS).

Attach entity_names to a metric when the request requires that metric separately for
specific entities. Use table_evidence_required for exact multi-value calculations,
comparisons, trends, correlations, anomaly detection, rankings, or aggregations. Text
may still be acceptable as supporting evidence. Set requires_all_selected_documents
only when the request explicitly compares or covers all selected documents.

Set source_evidence_required to false only for a source-independent synthetic/random
dataset request or a schema/profile-only recommendation that does not require cell
values. Otherwise set it to true.

Do not answer the request and do not produce an analysis plan."""

REQUIREMENTS_JSON_INSTRUCTIONS = """Return one JSON object with this exact shape:
{
  "operation": "comparison|trend|aggregation|correlation|anomaly_detection|ranking|distribution|lookup|summarization|other",
  "requirements": [{
    "kind": "metric|target|entity|period|dimension|unit|filter|topic",
    "name": "string",
    "aliases": ["strictly equivalent alias"],
    "required": true,
    "expected_data_type": "number|string|boolean|date|any",
    "unit": null,
    "entity_names": [],
    "filter_operator": null,
    "filter_values": []
  }],
  "groupings": [],
  "expected_granularity": null,
  "requires_join": false,
  "requires_all_selected_documents": false,
  "source_evidence_required": true,
  "table_evidence_required": false,
  "text_evidence_acceptable": true
}
For a filter, filter_operator must be one of equals, not_equals, greater_than,
greater_than_or_equal, less_than, less_than_or_equal, in, contains, or between.
For non-filter requirements, use null filter_operator and an empty filter_values list."""

# Only a follow-up question gets this, after the instructions above. Any other question
# is sent with exactly the instructions that it had before (P23 in
# docs/known-problems.md).
REQUIREMENTS_FOLLOW_UP_PROMPT = """user_request holds a follow-up question and the
earlier questions that it follows, in the order in which they were asked. Extract what
the follow-up question needs. Read it as a change to the earlier questions: keep their
metrics, dimensions and filters unless the follow-up question changes them. After
"Compare sales by region", the follow-up question "now only North" still needs the
sales metric and the region dimension, and adds a filter on North. When the follow-up
question is complete on its own and about something else, extract only that."""


def requirements_instructions(question: str) -> str:
    """Return this step's instructions for the question."""

    return (
        REQUIREMENTS_SYSTEM_PROMPT
        + "\n\n"
        + REQUIREMENTS_JSON_INSTRUCTIONS
        + for_a_follow_up(question, REQUIREMENTS_FOLLOW_UP_PROMPT)
    )


class AsyncRequirementsGenerator(Protocol):
    async def ainvoke(self, input: Any, **kwargs: Any) -> Any: ...


def requirements_model_name() -> str:
    return os.getenv(
        "DATA_ANALYSIS_REQUIREMENTS_MODEL",
        settings.main_llm_model,
    )


@lru_cache(maxsize=1)
def get_requirements_llm() -> AsyncRequirementsGenerator:
    llm = ChatOpenAI(
        model=requirements_model_name(),
        base_url=os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
        api_key=os.getenv("OPENROUTER_API_KEY"),
        temperature=0,
        max_retries=1,
        max_tokens=int(os.getenv("DATA_ANALYSIS_REQUIREMENTS_MAX_TOKENS", "2200")),
        timeout=float(os.getenv("DATA_ANALYSIS_REQUIREMENTS_TIMEOUT", "30")),
    )
    # JSON mode avoids provider-side grammar explosions from the richer internal
    # Pydantic schema while retaining local Pydantic validation and retry behavior.
    return llm.with_structured_output(
        RequirementsExtraction,
        method="json_mode",
    )


class RequirementsExtractor:
    """One focused LLM call with a single structured-output recovery attempt."""

    def __init__(
        self,
        generator: AsyncRequirementsGenerator | None = None,
        *,
        model: str | None = None,
    ) -> None:
        self._generator = generator
        self.model = model or requirements_model_name()

    async def extract(
        self,
        request: AnalysisRequest,
    ) -> tuple[RequirementsExtraction, int]:
        generator = self._generator or get_requirements_llm()
        payload = {
            "user_request": request.query,
            "selected_source_ids": list(request.selected_source_ids),
            "selected_source_count": len(request.selected_source_ids),
        }
        messages: list[Any] = [
            SystemMessage(content=requirements_instructions(request.query)),
            HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
        ]
        attempts = min(
            2,
            max(1, int(os.getenv("DATA_ANALYSIS_REQUIREMENTS_ATTEMPTS", "2"))),
        )
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                with measure_llm_call(
                    stage="requirements_extraction",
                    model=self.model,
                    prompt_version=REQUIREMENTS_PROMPT_VERSION,
                ):
                    response = await ask_model(lambda: generator.ainvoke(messages))
                parsed = (
                    response
                    if isinstance(response, RequirementsExtraction)
                    else RequirementsExtraction.model_validate(response)
                )
                return parsed, attempt
            except (
                OutputParserException,
                ValidationError,
                ValueError,
                TypeError,
            ) as exc:
                last_error = exc
                if attempt < attempts:
                    messages.append(
                        SystemMessage(
                            content=(
                                "Return one complete object matching the schema. "
                                "Do not add prose or omit required fields."
                            )
                        )
                    )
            except Exception as exc:
                last_error = exc
                break
        raise RuntimeError("requirements extraction failed") from last_error
