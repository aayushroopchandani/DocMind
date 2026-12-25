from __future__ import annotations

import json
import math
import os
import re
from functools import lru_cache
from typing import Any, Protocol

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from config.settings import settings

from ...ai_service import (
    AI_SERVICE_BUSY,
    AI_SERVICE_REFUSED,
    AIServiceError,
    ask_model,
)
from ..follow_up import for_a_follow_up
from ..models.plans import PLANNER_PROMPT_VERSION, PlanProposal
from ..models.runs import StageTokenUsage, TokenUsage
from ..observability import measure_llm_call
from .context import PlanningContext
from .contracts import PlanValidationIssue


PLANNER_SYSTEM_PROMPT = """You are a data-analysis execution planner. Produce a
strict, typed plan proposal, never executable code or prose. Use only the supplied
dataset aliases and stable column keys. Do not invent row counts that are unknown
until execution. Keep simple filters, sorting, top rows, selection, renaming,
missing-value fills, deduplication, aggregation, joins, pivoting and unpivoting on the
native executor. This capability profile does not provide Python, images, written
answers, machine learning, statistical tests, or arbitrary formulas. Never propose
those operations; explain their unavailability only when the requested work cannot be
represented by the supplied output contract.

Plan Schema 2.0 has no free-form executable expressions. Build filter predicates and
derived columns only from the closed expression AST in the output contract. Use
column_ref nodes with stable keys, typed literal nodes, and only declared operators.
Never return Python, SQL, raw spreadsheet formula text, function names, or code in an
expression. A filter AST must produce a boolean. A derived expression's inferred type
and unit must match output_column. Use safe_divide with an explicit zero_division
policy for division.

Literal types are matched strictly against the column they are compared with. A
literal compared to a currency column must use data_type "currency" and repeat that
column's exact unit; a percentage column needs data_type "percentage" and its unit.
Currency and percentage never match a plain number, decimal, or each other. Integer
columns reject fractional literals, and a date literal must be an ISO calendar date
such as "2026-08-16".

Never request external network access. Ask mode cannot write. Analyse mode may create
artifacts but cannot mutate workbooks. Edit mode may propose workbook writes, and
every workbook write must require final approval. Step provenance is deterministic
server metadata and may be omitted; never invent source identities because the backend
replaces that field from immutable input lineage before validation.
Estimates must be conservative upper bounds. A filter's output_rows must be null
because its result size is not known before execution, and rows_scanned must be at
least the known input row count. Copy existing source column keys exactly. Every new
column key, step ID, and alias must be a snake_case identifier containing only ASCII
letters, digits, and underscores; keep human-readable text in labels and titles.
Every step must declare the exact non-empty output schema.
Use the fewest steps needed for the request. Do not add redundant filters, pivots, or
renames when one typed operation already expresses the intent.
Use generate_dataset only when the user explicitly requests synthetic, random, mock,
or manually specified new rows. Supply a complete typed generation specification,
an exact positive row_count, a non-negative seed, one bounded rule per expected
column, and only declared constraints. Generate deterministic unique IDs instead of
personal identifiers. Money ranges use integer minor units and an explicit scale.
Never use generate_dataset to combine or summarize existing source datasets. For
cross-source comparisons, transform the existing aliases and join on a verified key.

For a workbook write, copy workbook_id, worksheet_id, revision, snapshot hash, and
source A1 range exactly from the supplied workbook guard and dataset provenance.
Never invent workbook identity fields. Use adjacent_right for requests that say next
to the current table, unless the user explicitly gives an exact output range.

The user's question is planning_context.prompt. The requirements are only an automatic
guess at what it means, and they can name columns that do not exist. Decide from the
question and the real columns. The question may use another word for a column, such as
revenue for "Sales". When it asks for a summary or a formula, return the table with the
numbers behind it.

The answer is always a table, and the page can draw a chart under it from that table.
You only choose the chart, in the chart field: {"type": "bar", "line", "area", "pie",
"scatter" or "histogram", "x": the column along the bottom, "y": the number columns to
draw, "series": a column that splits the rows into several colors, or null}. Use column
keys of the last step's expected_schema. Never add a step, a write intent or an expected
artifact for a chart, and don't mention it in assumptions. Choose line for numbers over
time, such as sales per month, and bar to compare groups, such as sales by region.
Choose area, pie, scatter or histogram only when the question asks for that chart, and
return the table that it needs. Area: like line, with sums or counts. Pie: x is the
names, and y is one column of sums or counts from an aggregate step. Scatter: each row
is one dot, x is one number column and y another. Histogram: return the rows themselves
and never count them into groups, x is the number column and y is empty. Draw numbers
together only when they have the same unit, and at most five of them. Set chart to null
when the answer is one number, when it is a list of rows and no chart was asked for,
and when the question says that it wants no chart. When the question asks for another
type of chart, such as a heatmap, write that type: the user is told that it isn't
available yet.

A question about an amount in one part of the data, such as the sales in one region,
asks for the total and not for the rows behind it. List rows only when the question
asks for them. Never add up rates or percentages. Add up prices only when the question
asks for their total, such as the total price after a discount, and return that total.

When the question asks for the highest, the lowest, the latest or a top 3, return only
those rows and not the rest of the table. Use one top_rows step for that: it sorts by
order_by and keeps the first rows, as many as limit says. With group_by, each group gets
its own, such as the best product in each region. For the first or the last 5 rows of
the table, leave order_by empty and set take. Use sort_rows only when every row belongs
in the answer.

A ratio per group, such as a profit margin per region, is one total divided by another.
Aggregate both columns first and divide after that. The average of the rows' own ratios
is a different number. A fixed amount per group, such as a rent per region, also comes
after the totals, so that it counts once per group.

A date column holds days such as 2025-01-31. A period column holds labels such as
2025-01, 2025 Q1 or FY2025, so compare it only with a label written like its examples.
For amounts per month, quarter or year, derive a period column with date_trunc. It gets
such labels, and keeps January 2024 and January 2025 apart. Use date_part only for what
repeats, such as weekdays, which run from 1 for Monday to 7 for Sunday.

A column of numbers, dates or yes/no answers can also hold a few other words. Then
odd_cells says how many and shows some of them. When the plan calculates, sorts or
compares amounts with that column, these cells count as empty on their own, so never
filter them out or convert the column for that. To look for such a word, compare the
column with it as a string.

Every row counts, also when two rows are exactly the same. When the question asks to
leave duplicate rows out, start with one deduplicate step that has every column of the
table in key_columns, and use its output for the next steps, such as the totals.

When the question needs data that no supplied column holds, and that cannot be
calculated from them either, never calculate something else in its place. Return only
{"cannot_answer": "..."}, with one short sentence that tells the user what is missing
from their data. Use no column keys or aliases in it.

An empty table is an answer too. When the statistics show that no row will match, such
as a search for missing values in columns that have none, return the plan anyway.

Otherwise return one JSON object with exactly: intent, assumptions, steps,
write_intents, expected_artifacts, chart. Do not include plan IDs, user IDs, versions,
approval decisions, diagnostics, hashes, or timestamps; the trusted backend supplies
those fields."""

# Only a follow-up question gets this, after the instructions above. Any other question
# is sent with exactly the instructions that it had before (P23).
PLANNER_FOLLOW_UP_PROMPT = """planning_context.prompt holds a follow-up question and the
earlier questions that it follows, in the order in which they were asked. Plan the
answer to the follow-up question. Read it as a change to the earlier questions: keep
what they asked for, such as the numbers, the groups, the filters and the chart, unless
the follow-up question changes it. After "Compare sales by region", the follow-up
question "now only North" asks for the sales of North only, and "by month instead" asks
for the sales by month. When the follow-up question is complete on its own and about
something else, plan only that. The plan always starts from the supplied datasets
again, never from an earlier answer."""


def planner_instructions(question: str) -> str:
    """Return the planner's instructions for this question."""

    return PLANNER_SYSTEM_PROMPT + for_a_follow_up(question, PLANNER_FOLLOW_UP_PROMPT)

_SCHEMA_PROMPT_OMISSIONS = frozenset(
    {
        "additionalProperties",
        "discriminator",
        "title",
        "description",
        "default",
        "examples",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "pattern",
        "format",
    }
)
_EXPRESSION_DEFINITIONS = (
    "LiteralExpression",
    "ColumnExpression",
    "UnaryExpression",
    "BinaryExpression",
    "CompareExpression",
    "SetExpression",
    "BetweenExpression",
    "BooleanExpression",
    "CaseWhenExpression",
    "CoalesceExpression",
    "CastExpression",
    "DatePartExpression",
    "DateTruncExpression",
    "StringTransformExpression",
    "NullCheckExpression",
)
_UNAVAILABLE_STEP_DEFINITIONS = frozenset(
    {
        "ComposeResponseStep",
        "StatisticalTestStep",
        "TrainModelStep",
        "VisualizationStep",
    }
)


class AsyncPlanGenerator(Protocol):
    async def ainvoke(self, input: Any, **kwargs: Any) -> Any: ...


class PlannerInvocation(BaseModel):
    proposal: PlanProposal
    model: str = Field(min_length=1, max_length=200)
    prompt_version: str = PLANNER_PROMPT_VERSION
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    stage_usage: StageTokenUsage | None = None

    model_config = ConfigDict(extra="forbid", frozen=True)


# The planner's own reply that the data doesn't hold what the question asks for.
CANNOT_ANSWER = "planner_cannot_answer"
# No reply at all, so there is nothing that a second look could repair.
NO_REPLY = frozenset({"planner_unavailable", AI_SERVICE_BUSY, AI_SERVICE_REFUSED})


class PlannerOutputError(RuntimeError):
    """The model failed to produce a typed proposal; raw output stays private."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        schema_issues: tuple[tuple[str, str], ...] = (),
        token_usage: TokenUsage | None = None,
        stage_usage: StageTokenUsage | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.schema_issues = schema_issues
        self.token_usage = token_usage or TokenUsage()
        self.stage_usage = stage_usage


class AnalysisPlanner(Protocol):
    async def propose(self, context: PlanningContext) -> PlannerInvocation: ...

    async def repair(
        self,
        context: PlanningContext,
        *,
        original: PlanProposal | None,
        issues: tuple[PlanValidationIssue, ...],
    ) -> PlannerInvocation: ...


def planning_model_name() -> str:
    return os.getenv(
        "DATA_ANALYSIS_PLANNER_MODEL",
        settings.main_llm_model,
    )


class JsonPlanner:
    """Ask the model for plain JSON; `PlanProposal` checks the reply later.

    LangChain's `with_structured_output` is avoided on purpose. Before it sends
    anything, it unfolds the whole plan schema into a tree. Plan expressions
    contain each other, so that tree has trillions of parts, and the backend
    froze without ever contacting the model.
    """

    def __init__(self, llm: ChatOpenAI) -> None:
        self._llm = llm.bind(response_format={"type": "json_object"})

    async def ainvoke(self, input: Any, **kwargs: Any) -> dict[str, Any]:
        raw = await self._llm.ainvoke(input, **kwargs)
        return {"raw": raw, "parsed": None, "parsing_error": None}


@lru_cache(maxsize=1)
def get_planning_llm() -> AsyncPlanGenerator:
    llm = ChatOpenAI(
        model=planning_model_name(),
        base_url=os.getenv(
            "OPENROUTER_BASE_URL",
            "https://openrouter.ai/api/v1",
        ),
        api_key=os.getenv("OPENROUTER_API_KEY"),
        temperature=0,
        max_retries=1,
        max_tokens=int(os.getenv("DATA_ANALYSIS_PLANNER_MAX_TOKENS", "8000")),
        timeout=float(os.getenv("DATA_ANALYSIS_PLANNER_TIMEOUT", "60")),
    )
    # Gemini rejects the complete discriminated-union schema as having too many
    # constrained states. JSON mode remains provider-enforced JSON; the compact
    # contract is sent in-band and Pydantic remains the strict authority after
    # generation.
    return JsonPlanner(llm)


class TypedAnalysisPlanner:
    """One initial proposal plus one explicit validator-guided repair call."""

    def __init__(
        self,
        generator: AsyncPlanGenerator | None = None,
        *,
        model: str | None = None,
    ) -> None:
        self._generator = generator
        self.model = model or planning_model_name()

    async def propose(self, context: PlanningContext) -> PlannerInvocation:
        payload = {
            "planning_context": _model_context(context),
            "output_contract": _planner_output_contract(),
        }
        return await self._invoke(
            [
                SystemMessage(content=planner_instructions(context.prompt)),
                HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
            ],
            context=context,
            stage="planning",
        )

    async def repair(
        self,
        context: PlanningContext,
        *,
        original: PlanProposal | None,
        issues: tuple[PlanValidationIssue, ...],
    ) -> PlannerInvocation:
        safe_issues = [
            {
                "code": issue.code,
                "layer": issue.layer.value,
                "message": issue.message,
                "path": issue.path,
            }
            for issue in issues[:100]
        ]
        payload = {
            "planning_context": _model_context(context),
            "output_contract": _planner_output_contract(),
            "original_plan": (
                original.model_dump(mode="json") if original is not None else None
            ),
            "validation_errors": safe_issues,
            "instruction": (
                "Return one complete corrected proposal. Change only what is "
                "needed to resolve every validation error."
            ),
        }
        return await self._invoke(
            [
                SystemMessage(content=planner_instructions(context.prompt)),
                HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
            ],
            context=context,
            stage="plan_repair",
        )

    async def _invoke(
        self,
        messages: list[Any],
        *,
        context: PlanningContext,
        stage: str,
    ) -> PlannerInvocation:
        generator = self._generator or get_planning_llm()
        measurement = None
        try:
            with measure_llm_call(
                stage=stage,
                model=self.model,
                prompt_version=PLANNER_PROMPT_VERSION,
            ) as measurement:
                response = await ask_model(lambda: generator.ainvoke(messages))
        except AIServiceError as exc:
            stage_usage = measurement.result if measurement else None
            raise PlannerOutputError(
                str(exc),
                code=exc.code,
                token_usage=(stage_usage.usage if stage_usage else None),
                stage_usage=stage_usage,
            ) from exc
        except (
            OutputParserException,
            ValidationError,
            ValueError,
            TypeError,
        ) as exc:
            stage_usage = measurement.result if measurement else None
            raise PlannerOutputError(
                "The planner returned an invalid typed response.",
                code="planner_schema_invalid",
                token_usage=(stage_usage.usage if stage_usage else None),
                stage_usage=stage_usage,
            ) from exc
        except Exception as exc:
            stage_usage = measurement.result if measurement else None
            raise PlannerOutputError(
                "The AI model gave no answer. Please try again.",
                code="planner_unavailable",
                token_usage=(stage_usage.usage if stage_usage else None),
                stage_usage=stage_usage,
            ) from exc

        raw: object = response
        parsed: object | None = response
        if isinstance(response, dict) and (
            "parsed" in response or "parsing_error" in response
        ):
            parsed = response.get("parsed")
            raw = response.get("raw")
        token_usage = _usage(raw)
        stage_usage = measurement.result if measurement is not None else None
        if stage_usage is None:
            stage_usage = StageTokenUsage(
                stage=stage,
                model=self.model,
                prompt_version=PLANNER_PROMPT_VERSION,
                usage=token_usage,
            )
        elif token_usage.total_tokens > stage_usage.usage.total_tokens:
            stage_usage = stage_usage.model_copy(update={"usage": token_usage})
        token_usage = stage_usage.usage
        try:
            if parsed is None:
                parsed = _raw_json(raw)
            parsed = _tidy(parsed)
            if reason := _cannot_answer(parsed):
                raise PlannerOutputError(
                    reason,
                    code=CANNOT_ANSWER,
                    token_usage=token_usage,
                    stage_usage=stage_usage,
                )
            proposal = (
                parsed
                if isinstance(parsed, PlanProposal)
                else PlanProposal.model_validate(
                    _normalize_proposal_payload(parsed, context)
                )
            )
        except ValidationError as exc:
            raise PlannerOutputError(
                "The planner returned an invalid typed response.",
                code="planner_schema_invalid",
                schema_issues=_safe_schema_issues(exc),
                token_usage=token_usage,
                stage_usage=stage_usage,
            ) from exc
        except (ValueError, TypeError) as exc:
            raise PlannerOutputError(
                "The planner returned incomplete or malformed JSON.",
                code="planner_schema_invalid",
                schema_issues=(("plan", "Return one complete JSON object."),),
                token_usage=token_usage,
                stage_usage=stage_usage,
            ) from exc
        return PlannerInvocation(
            proposal=proposal,
            model=self.model,
            token_usage=token_usage,
            stage_usage=stage_usage,
        )


def _model_context(context: PlanningContext) -> dict[str, object]:
    data = context.model_dump(
        mode="json",
        exclude={"user_id", "workspace_id"},
    )
    for dataset in data["dataset_summaries"]:
        for column in dataset["columns"]:
            if column["odd_cells"] is None:
                # Nearly every column, so this would only make the question longer.
                del column["odd_cells"]
            # The user gets a note about it, and a plan can't convert currencies.
            del column["mixed_units"]
    return data


@lru_cache(maxsize=1)
def _planner_output_contract() -> dict[str, object]:
    schema = _compact_planner_schema(PlanProposal.model_json_schema())
    contract = _prune_schema(schema)
    if not isinstance(contract, dict):  # pragma: no cover - Pydantic contract
        raise RuntimeError("planner output contract must be a JSON object")
    return contract


def _compact_planner_schema(schema: dict[str, object]) -> dict[str, object]:
    """Deduplicate recursive AST unions and hide unavailable step variants."""

    expression_refs = frozenset(
        f"#/$defs/{name}" for name in _EXPRESSION_DEFINITIONS
    )

    def compact(value: object) -> object:
        if isinstance(value, dict):
            variants = value.get("oneOf")
            if isinstance(variants, list):
                refs = frozenset(
                    str(item.get("$ref"))
                    for item in variants
                    if isinstance(item, dict) and "$ref" in item
                )
                if refs == expression_refs and len(variants) == len(expression_refs):
                    return {"$ref": "#/$defs/Expression"}
            return {key: compact(item) for key, item in value.items()}
        if isinstance(value, list):
            return [compact(item) for item in value]
        return value

    compacted = compact(schema)
    if not isinstance(compacted, dict):  # pragma: no cover - local invariant
        raise RuntimeError("planner schema compaction failed")
    definitions = compacted.get("$defs")
    if not isinstance(definitions, dict):  # pragma: no cover - Pydantic contract
        raise RuntimeError("planner schema definitions are missing")
    definitions["Expression"] = {
        "oneOf": [
            {"$ref": f"#/$defs/{name}"} for name in _EXPRESSION_DEFINITIONS
        ]
    }
    for name in _UNAVAILABLE_STEP_DEFINITIONS:
        definitions.pop(name, None)

    properties = compacted.get("properties")
    if isinstance(properties, dict):
        steps = properties.get("steps")
        if isinstance(steps, dict):
            items = steps.get("items")
            if isinstance(items, dict) and isinstance(items.get("oneOf"), list):
                unavailable_refs = {
                    f"#/$defs/{name}" for name in _UNAVAILABLE_STEP_DEFINITIONS
                }
                items["oneOf"] = [
                    item
                    for item in items["oneOf"]
                    if not (
                        isinstance(item, dict)
                        and item.get("$ref") in unavailable_refs
                    )
                ]

    for definition_name, property_name in (
        ("ArtifactWriteIntent", "artifact_kind"),
        ("ExpectedArtifact", "kind"),
    ):
        definition = definitions.get(definition_name)
        if not isinstance(definition, dict):
            continue
        definition_properties = definition.get("properties")
        if not isinstance(definition_properties, dict):
            continue
        kind = definition_properties.get(property_name)
        if isinstance(kind, dict) and isinstance(kind.get("enum"), list):
            kind["enum"] = [
                value for value in kind["enum"] if value not in {"chart", "model"}
            ]
    return compacted


def _prune_schema(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: _prune_schema(item)
            for key, item in value.items()
            if key not in _SCHEMA_PROMPT_OMISSIONS
        }
    if isinstance(value, list):
        return [_prune_schema(item) for item in value]
    return value


def _usage(raw: object) -> TokenUsage:
    metadata = getattr(raw, "usage_metadata", None)
    if not isinstance(metadata, dict):
        return TokenUsage()
    try:
        input_tokens = max(0, int(metadata.get("input_tokens") or 0))
        output_tokens = max(0, int(metadata.get("output_tokens") or 0))
    except (TypeError, ValueError):
        return TokenUsage()
    return TokenUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
    )


# Gemini writes a line such as `-estimate: {` now and then, with a stray dash.
_STRAY_DASH = re.compile(r'^(\s*)-\s*"?(\w+)"?(?=\s*:)', re.MULTILINE)


def _raw_json(raw: object) -> object:
    content = getattr(raw, "content", None)
    if not isinstance(content, str) or not content.strip():
        raise ValueError("planner response did not contain JSON text")
    try:
        return json.loads(content)
    except ValueError:
        return json.loads(_STRAY_DASH.sub(r'\1"\2"', content))


def _tidy(value: object) -> object:
    """Remove two slips that Gemini makes now and then.

    One is a space in a key, such as " estimate". The other is a rule for dividing by
    zero where nothing is divided. The whole plan was refused for either of them.
    """

    if isinstance(value, list):
        return [_tidy(item) for item in value]
    if not isinstance(value, dict):
        return value
    output = {str(key).strip(): _tidy(item) for key, item in value.items()}
    if output.get("kind") == "binary" and output.get("operator") != "safe_divide":
        output.pop("zero_division", None)
    return output


def _cannot_answer(reply: object) -> str:
    """Return why the data can't answer the question, if the planner says so."""

    reason = reply.get("cannot_answer") if isinstance(reply, dict) else None
    return " ".join(reason.split())[:500] if isinstance(reason, str) else ""


def _normalize_proposal_payload(value: object, context: PlanningContext) -> object:
    """Normalize harmless provider formatting before strict Pydantic parsing."""

    if not isinstance(value, dict):
        return value
    output = _chart_only_in_its_field(value)
    output.pop("cannot_answer", None)
    steps = output.get("steps")
    if isinstance(steps, list):
        output["steps"] = [
            _normalize_step_payload(step) if isinstance(step, dict) else step
            for step in steps
        ]
    intents = output.get("write_intents")
    if isinstance(intents, list):
        output["write_intents"] = [
            _normalize_write_intent_payload(intent)
            if isinstance(intent, dict)
            else intent
            for intent in intents
            # A mistake in a write that is never made can't spoil the answer.
            if context.makes_write(
                intent.get("kind") if isinstance(intent, dict) else None
            )
        ]
    artifacts = output.get("expected_artifacts")
    if isinstance(artifacts, list):
        # The title is only shown, so a plan without one is still a good plan.
        output["expected_artifacts"] = [
            {**artifact, "title": artifact.get("title") or "Result"}
            if isinstance(artifact, dict)
            else artifact
            for artifact in artifacts
        ]
    return _normalize_column_identifiers(output)


_CHART_KINDS = frozenset(
    {"chart", "generate_chart", "generate_visualization", "visualization", "plot"}
)


def _chart_only_in_its_field(reply: dict[str, object]) -> dict[str, object]:
    """Move a chart that the model wrote as a step, a write or an artifact.

    A chart is no calculation. As a step it would become the result, and the table
    would be lost. So it only counts in the chart field, where a mistake in it can't
    cost the answer (P22 in docs/known-problems.md).
    """

    output = dict(reply)

    def is_chart(item: object, *names: str) -> bool:
        if not isinstance(item, dict):
            return False
        kinds = (item.get(name) for name in names)
        return any(isinstance(kind, str) and kind in _CHART_KINDS for kind in kinds)

    steps = output.get("steps")
    if isinstance(steps, list):
        drawn = [step for step in steps if is_chart(step, "kind")]
        read = {
            alias
            for step in steps
            if isinstance(step, dict) and step not in drawn
            for alias in (
                step.get("input_alias"),
                step.get("left_alias"),
                step.get("right_alias"),
            )
        }
        # A table that a later step reads has to stay, whatever it calls itself.
        drawn = [step for step in drawn if step.get("output_alias") not in read]
        output["steps"] = [step for step in steps if step not in drawn]
        if drawn and output.get("chart") is None:
            step = drawn[-1]
            output["chart"] = {
                "type": step.get("chart_type") or step.get("type"),
                "x": step.get("x_column") or step.get("x"),
                "y": step.get("y_columns") or step.get("y"),
                "series": step.get("group_column") or step.get("series"),
            }
    for field, names in (
        ("write_intents", ("artifact_kind",)),
        ("expected_artifacts", ("kind",)),
    ):
        items = output.get(field)
        if isinstance(items, list):
            output[field] = [item for item in items if not is_chart(item, *names)]
    return output


def _normalize_step_payload(step: dict[str, object]) -> dict[str, object]:
    output = dict(step)
    schema = output.get("expected_schema")
    if output.get("kind") == "derive_column" and isinstance(schema, list) and schema:
        # The new column is the last one in the step's own schema.
        output.setdefault("output_column", schema[-1])
    estimate = output.get("estimate")
    if isinstance(estimate, dict):
        normalized_estimate = dict(estimate)
        for key in (
            "rows_scanned",
            "cells_written",
            "memory_mb",
            "chart_cardinality",
        ):
            normalized_estimate[key] = _coerce_number(
                normalized_estimate.get(key),
                integer=True,
                default=0,
            )
        normalized_estimate["output_rows"] = _coerce_number(
            normalized_estimate.get("output_rows"),
            integer=True,
            default=None,
        )
        for key in (
            "duration_seconds",
            "estimated_cost_usd",
        ):
            normalized_estimate[key] = _coerce_number(
                normalized_estimate.get(key),
                integer=False,
                default=0.0,
            )
        output["estimate"] = normalized_estimate
    if output.get("kind") == "generate_dataset":
        generation = output.get("generation")
        if isinstance(generation, dict):
            normalized_generation = dict(generation)
            normalized_generation["row_count"] = _coerce_number(
                normalized_generation.get("row_count"),
                integer=True,
                default=None,
            )
            normalized_generation["seed"] = _coerce_number(
                normalized_generation.get("seed"),
                integer=True,
                default=None,
            )
            output["generation"] = normalized_generation
    return output


def _normalize_write_intent_payload(
    intent: dict[str, object],
) -> dict[str, object]:
    output = dict(intent)
    target = output.get("target")
    if not isinstance(target, dict):
        return output
    normalized_target = dict(target)
    aliases = {
        "workbook_revision": "base_workbook_revision",
        "snapshot_hash": "base_snapshot_hash",
    }
    for source, destination in aliases.items():
        if destination not in normalized_target and source in normalized_target:
            normalized_target[destination] = normalized_target.pop(source)
    normalized_target["base_workbook_revision"] = _coerce_number(
        normalized_target.get("base_workbook_revision"),
        integer=True,
        default=0,
    )
    output["target"] = normalized_target
    return output


def _coerce_number(
    value: object,
    *,
    integer: bool,
    default: int | float | None,
) -> int | float | None:
    if value is None or isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number) or number < 0:
        return default
    return math.ceil(number) if integer else number


_COLUMN_SYMBOL_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,119}$")
_COLUMN_REFERENCE_FIELDS = frozenset(
    {
        "column_key",
        "source_key",
        "input_column_key",
        "output_key",
        "left_column_key",
        "right_column_key",
        "pivot_column",
        "value_column",
        "target_column",
        "x_column",
        "group_column",
    }
)
_COLUMN_REFERENCE_LIST_FIELDS = frozenset(
    {
        "columns",
        "column_keys",
        "key_columns",
        "referenced_columns",
        "group_by",
        "index_columns",
        "value_columns",
        "feature_columns",
        "y_columns",
    }
)


def _normalize_column_identifiers(value: object) -> object:
    replacements: dict[str, str] = {}
    used: set[str] = set()

    def collect(node: object) -> None:
        if isinstance(node, dict):
            is_column = {"key", "label", "data_type"} <= set(node)
            if is_column and isinstance(node.get("key"), str):
                key = str(node["key"])
                if _COLUMN_SYMBOL_RE.fullmatch(key):
                    used.add(key)
                else:
                    replacements.setdefault(key, _unique_symbol(key, used))
            if (
                {"source_key", "output_key", "output_label"} <= set(node)
                and isinstance(node.get("output_key"), str)
            ):
                key = str(node["output_key"])
                if _COLUMN_SYMBOL_RE.fullmatch(key):
                    used.add(key)
                else:
                    replacements.setdefault(key, _unique_symbol(key, used))
            for item in node.values():
                collect(item)
        elif isinstance(node, list):
            for item in node:
                collect(item)

    def replace(node: object, *, field: str | None = None) -> object:
        if isinstance(node, dict):
            output: dict[str, object] = {}
            is_column = {"key", "label", "data_type"} <= set(node)
            for key, item in node.items():
                if (
                    key == "key"
                    and is_column
                    and isinstance(item, str)
                    and item in replacements
                ):
                    output[key] = replacements[item]
                elif (
                    key in _COLUMN_REFERENCE_FIELDS
                    and isinstance(item, str)
                    and item in replacements
                ):
                    output[key] = replacements[item]
                else:
                    output[key] = replace(item, field=key)
            return output
        if isinstance(node, list):
            if field in _COLUMN_REFERENCE_LIST_FIELDS:
                return [
                    replacements.get(item, item) if isinstance(item, str) else item
                    for item in node
                ]
            return [replace(item, field=field) for item in node]
        return node

    collect(value)
    return replace(value)


def _unique_symbol(value: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9_]+", "_", value).strip("_").lower()
    if not base:
        base = "column"
    if not (base[0].isalpha() or base[0] == "_"):
        base = f"column_{base}"
    base = base[:120]
    candidate = base
    suffix = 2
    while candidate in used:
        suffix_text = f"_{suffix}"
        candidate = f"{base[: 120 - len(suffix_text)]}{suffix_text}"
        suffix += 1
    used.add(candidate)
    return candidate


def _safe_schema_issues(
    error: ValidationError,
) -> tuple[tuple[str, str], ...]:
    output: list[tuple[str, str]] = []
    for issue in error.errors(include_input=False, include_url=False)[:40]:
        path = ".".join(str(segment) for segment in issue.get("loc", ()))
        message = " ".join(str(issue.get("msg") or "Invalid value.").split())
        output.append((path[:300] or "plan", message[:500]))
    return tuple(output) or (("plan", "The response did not match the contract."),)


__all__ = [
    "CANNOT_ANSWER",
    "AnalysisPlanner",
    "AsyncPlanGenerator",
    "PlannerInvocation",
    "PlannerOutputError",
    "TypedAnalysisPlanner",
    "get_planning_llm",
    "planning_model_name",
]
