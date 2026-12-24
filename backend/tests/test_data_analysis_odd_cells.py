"""One odd cell in a column, such as "pending" among the sales.

This is P32 in docs/known-problems.md. Such a cell stopped every question about the
sheet, also when the question didn't need its column. And some values changed without a
warning: the zip code 02104 lost its zero, and "Maybe" became "No".

`WholeAnswerPathTests` in tests/test_data_analysis_answer_path.py asks whole questions.
"""

from __future__ import annotations

import json
import unittest
from collections.abc import Collection
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from scripts.data_analysis_agent.analysis.models import (
    ColumnProfile,
    MaterializationType,
    NormalizationResult,
    OddCells,
    ProfiledDataType,
    RetrievedTableReference,
)
from scripts.data_analysis_agent.analysis.services.hydration import (
    _pinned_dataset_reference,
)
from scripts.data_analysis_agent.analysis.services.preparation import (
    DeterministicDatasetTransformer,
    SelectedDataset,
    build_cleaning_recipe,
)
from scripts.data_analysis_agent.analysis.services.preparation.runner import _reference
from scripts.data_analysis_agent.analysis.services.profiling import (
    DeterministicDatasetProfiler,
)
from scripts.data_analysis_agent.analysis.services.profiling.inference import (
    observe_value,
    read_number,
)
from scripts.data_analysis_agent.analysis.services.profiling.statistics import fits_type
from scripts.data_analysis_agent.extraction.utils.table_extractor import _parse_scalar
from scripts.data_analysis_agent.runtime.execution.native import staging
from scripts.data_analysis_agent.runtime.models.plans import PlanColumn, PlanDataType
from scripts.data_analysis_agent.runtime.models.runs import AnalysisMode, AnalysisRun
from scripts.data_analysis_agent.runtime.planning.context import (
    PlanningContext,
    PlanningContextBuilder,
)
from scripts.data_analysis_agent.runtime.planning.contracts import (
    ExecutorCapabilities,
    PlanningExecutionResult,
)
from scripts.data_analysis_agent.runtime.planning.planner import TypedAnalysisPlanner
from scripts.data_analysis_agent.runtime.planning.service import (
    AnalysisPlanningService,
    _odd_cells_message,
)
from tests.test_data_analysis_phase7_runtime_adapter import _dataset_handle
from tests.test_data_analysis_phase8_planning import _PlanningRepository, _requirements
from tests.test_data_analysis_preparation import (
    _dataset_and_profile,
    _profiles,
    _raw_table,
)
from tests.test_data_analysis_sheet_tables import read_tables
from tests.whole_backend import Question, snapshot_from_the_page


_HASH = "a" * 64
_LONG_ID = "12345678901234567890"


@dataclass(frozen=True)
class _Prepared:
    """A sheet as the planner and the engine get it."""

    columns: tuple[ColumnProfile, ...]
    context: PlanningContext
    rows: tuple[dict[str, Any], ...]
    odd_columns: frozenset[str]
    needed_cleaning: bool

    def key(self, label: str) -> str:
        (dataset,) = self.context.input_datasets
        (key,) = (column.key for column in dataset.columns if column.label == label)
        return key

    def loaded_as(self, data_type: PlanDataType, label: str) -> list[Any]:
        """Return a column the way the engine reads it for a plan."""

        key = self.key(label)
        return staging.build_frame(
            (PlanColumn(key=key, label=label, data_type=data_type),),
            self.rows,
            odd_columns=self.odd_columns,
        )[key].to_list()


def _prepare(*sheet: tuple[Any, ...], dates: Collection[str] = ()) -> _Prepared:
    """Take a sheet through reading, typing and cleaning, up to the planner."""

    question = Question("Show sales by region", sheet, date_columns=tuple(dates))
    *_, table = read_tables(snapshot_from_the_page(question))
    handle = table.handle(storage=_dataset_handle().storage)
    dataset = _pinned_dataset_reference(
        handle=handle,
        reference=RetrievedTableReference(
            table_id=table.dataset_id,
            document_id=table.source_container_id,
        ),
    )
    profile = DeterministicDatasetProfiler().profile(dataset, table)
    recipe = build_cleaning_recipe(dataset=dataset, profile=profile)
    transformed = DeterministicDatasetTransformer().transform(
        dataset=dataset,
        profile=profile,
        table=table,
        recipe=recipe,
    )
    reference = _reference(
        selected=SelectedDataset(dataset, profile, (), is_base_evidence=True),
        recipe=recipe,
        cache_key=_HASH,
        transformed=transformed,
        input_row_count=len(table.rows),
    )
    cleaned = recipe.materialization is MaterializationType.MATERIALIZED_DATASET
    context = PlanningContextBuilder(
        capabilities=ExecutorCapabilities(native_execution_ready=True)
    ).build(
        run=_run(),
        dataset_handles=(handle,),
        requirements=_requirements(),
        profiles=_profiles(profile),
        normalization=NormalizationResult(
            run_id=_run().run_id,
            input_evidence_signature=_HASH,
            status="ready",
            datasets=(reference,),
            selected_dataset_count=1,
            prepared_dataset_count=1,
            cache_hit_count=0,
            passthrough_count=int(not cleaned),
            materialized_count=int(cleaned),
            total_input_rows=reference.input_row_count,
            total_output_rows=reference.output_row_count,
            can_analyze=True,
        ),
    )
    return _Prepared(
        columns=profile.columns,
        context=context,
        rows=transformed.rows if cleaned else tuple(table.rows),
        odd_columns=frozenset(
            column.key for column in reference.columns if column.odd_cells
        ),
        needed_cleaning=cleaned,
    )


def _run() -> AnalysisRun:
    return AnalysisRun(
        run_id="00000000-0000-4000-8000-000000000001",
        user_id="user-1",
        workspace_id="workspace-1",
        chat_id="chat-1",
        idempotency_key="idempotency-1",
        request_fingerprint=_HASH,
        mode=AnalysisMode.ASK,
        prompt="Show sales by region",
    )


def _profile_of(*sales: Any) -> ColumnProfile:
    """Return what the agent makes of a column in a sheet."""

    regions = [f"Region {number}" for number in range(len(sales))]
    _, profile = _prepare(("Region", "Sales"), *zip(regions, sales)).columns
    return profile


class NumberTests(unittest.TestCase):
    """Finding a number and loading it use the same reader, so they always agree."""

    def test_numbers_written_as_text(self) -> None:
        for text, number in {
            "1234.5": "1234.5",
            "1,234.5": "1234.5",
            "12,34,567.5": "1234567.5",
            "1.234,5": "1234.5",
            "1.234.567": "1234567",
            "1 234,5": "1234.5",
            "0,5": "0.5",
            "3,5": "3.5",
            ".5": "0.5",
            "-5": "-5",
            "−5": "-5",
            "(500)": "-500",
            "$1,234.50": "1234.50",
            "$(500)": "-500",
            "US$ 1,200": "1200",
            "₹12,34,567": "1234567",
            "1.200,50 €": "1200.50",
            "12.5%": "12.5",
        }.items():
            with self.subTest(text):
                self.assertEqual(read_number(text), Decimal(number))

    def test_text_that_is_not_a_number(self) -> None:
        for text in (
            "pending",
            "14a",
            "50 pcs",
            "#DIV/0!",
            "1,234,56",
            "1, 2",
            "12 34",
            "1e5",
            "nan",
            "inf",
            "",
        ):
            with self.subTest(text):
                self.assertIsNone(read_number(text))

    def test_a_code_would_lose_something_as_a_number(self) -> None:
        for code in ("02104", "007", _LONG_ID, "+4915112345000", "+49 151 12345000"):
            with self.subTest(code):
                self.assertIsNone(read_number(code))

    def test_codes_in_a_pdf_table(self) -> None:
        self.assertEqual(
            [_parse_scalar(text) for text in ("02104", _LONG_ID, "10001", "0", "0.5")],
            ["02104", _LONG_ID, 10001, 0, 0.5],
        )


class ColumnTypeTests(unittest.TestCase):
    def test_most_cells_decide(self) -> None:
        for name, values, expected, odd in (
            ("one word", (100, 50, "pending", 20), "integer", ("pending",)),
            ("40% words", (1.5, "x", 2, "y", 3), "number", ("x", "y")),
            ("days", ("2025-01-05", "TBD", "2025-01-17"), "date", ("TBD",)),
            ("yes and no", ("Yes", "Maybe", "No"), "boolean", ("Maybe",)),
            # An error says nothing about what the column is for.
            ("errors", (100, "#N/A", "#DIV/0!", "#N/A"), "integer", ("#N/A", "#DIV/0!")),
            # These amounts could be years as well.
            ("amounts", (2024, 1500, 990, "none yet"), "integer", ("none yet",)),
        ):
            with self.subTest(name):
                profile = _profile_of(*values)

                self.assertEqual(profile.inferred_type.value, expected)
                self.assertEqual(profile.odd_cells.examples, odd)
                self.assertNotIn(odd[0], profile.example_values)

    def test_half_isnt_enough(self) -> None:
        profile = _profile_of("M", 39, "L", 41)

        self.assertNotIn(profile.inferred_type.value, {"integer", "number"})
        self.assertIsNone(profile.odd_cells)

    def test_codes_are_text(self) -> None:
        for name, values in {
            "zip codes": ("02104", 10001, 60601, 94105),
            "long IDs": (_LONG_ID, "12345678901234567891"),
            "phone numbers": ("+4915112345000", "+4915112345001"),
        }.items():
            with self.subTest(name):
                profile = _profile_of(*values)

                self.assertEqual(profile.inferred_type, ProfiledDataType.STRING)
                self.assertIsNone(profile.odd_cells)

    def test_nearly_all_have_to_agree_in_a_pdf(self) -> None:
        """A table is cut out of a page there, so it can hold parts of something else."""

        for words, expected in ((1, "integer"), (3, "mixed")):
            with self.subTest(words=words):
                values = [*range(100, 120 - words), *["pending"] * words]
                _, profile = _dataset_and_profile(
                    _raw_table(
                        "pdf",
                        columns=[
                            {"key": key, "label": key, "type": "string"}
                            for key in ("region", "sales")
                        ],
                        rows=[
                            {"region": f"Region {number}", "sales": value}
                            for number, value in enumerate(values)
                        ],
                    )
                )

                self.assertEqual(profile.columns[1].inferred_type.value, expected)

    def test_the_place_of_the_first_one(self) -> None:
        for name, rows, cell in (
            (
                "a table at the top",
                (("Region", "Sales"), ("A", 1), ("B", "?"), ("C", 3)),
                "B3",
            ),
            (
                "below a title",
                (
                    ("Report", None),
                    (None, None),
                    ("Region", "Sales"),
                    ("A", 1),
                    ("B", 2),
                    ("C", "?"),
                ),
                "B6",
            ),
            (
                "below an empty row",
                (
                    ("Region", "Sales"),
                    ("A", 1),
                    ("B", 2),
                    (None, None),
                    ("A", "?"),
                    ("B", 4),
                ),
                "B5",
            ),
            (
                "below a total that is left out",
                (
                    ("Region", "Sales"),
                    ("A", 1),
                    ("B", 2),
                    ("Total A and B", 3),
                    ("C", "?"),
                    ("D", 4),
                ),
                "B5",
            ),
        ):
            with self.subTest(name):
                _, sales = _prepare(*rows).columns

                self.assertEqual(sales.odd_cells.first_cell, cell)


class LoadedValueTests(unittest.TestCase):
    """The plan decides if a column is loaded as numbers or as the user wrote it."""

    sheets = {
        "as it is": (
            ("Region", "Sales", "Paid", "Room", "Start"),
            ("North", 100, "Yes", 101, 45658),
            ("South", "pending", "Maybe", "14a", "TBD"),
            ("East", 90.5, "No", 103, 45660),
            ("West", 60, "Yes", 104, 45661),
        ),
        # The months make a sheet need cleaning, and that rewrites every value.
        "cleaned": (
            ("Region", "Sales", "Paid", "Room", "Start", "Month"),
            ("North", 100, "Yes", 101, 45658, "Jan 2025"),
            ("South", "pending", "Maybe", "14a", "TBD", "Feb 2025"),
            ("East", 90.5, "No", 103, 45660, "Mar 2025"),
            ("West", 60, "Yes", 104, 45661, "Apr 2025"),
        ),
    }

    def test_an_odd_cell_is_empty_in_a_calculation(self) -> None:
        for name, sheet in self.sheets.items():
            with self.subTest(name):
                loaded = _prepare(*sheet, dates=("Start",))

                self.assertEqual(loaded.needed_cleaning, name == "cleaned")
                for label, data_type, values in (
                    ("Sales", PlanDataType.DECIMAL, [100, None, 90.5, 60]),
                    ("Paid", PlanDataType.BOOLEAN, [True, None, False, True]),
                    ("Room", PlanDataType.INTEGER, [101, None, 103, 104]),
                ):
                    self.assertEqual(loaded.loaded_as(data_type, label), values)
                self.assertEqual(
                    [
                        day and day.isoformat()
                        for day in loaded.loaded_as(PlanDataType.DATE, "Start")
                    ],
                    ["2025-01-01", None, "2025-01-03", "2025-01-04"],
                )

    def test_a_label_stays_as_the_user_wrote_it(self) -> None:
        for name, sheet in self.sheets.items():
            with self.subTest(name):
                loaded = _prepare(*sheet, dates=("Start",))

                for label, values in {
                    "Sales": ["100", "pending", "90.5", "60"],
                    "Paid": ["Yes", "Maybe", "No", "Yes"],
                    "Room": ["101", "14a", "103", "104"],
                    "Start": ["2025-01-01", "TBD", "2025-01-03", "2025-01-04"],
                }.items():
                    self.assertEqual(
                        loaded.loaded_as(PlanDataType.STRING, label),
                        values,
                    )

    def test_a_value_is_written_like_in_a_sheet(self) -> None:
        columns = (PlanColumn(key="x", label="X", data_type=PlanDataType.STRING),)
        values = [101.0, 0.1 + 0.2, 7, True, False, "007", None]

        frame = staging.build_frame(columns, [{"x": value} for value in values])

        self.assertEqual(
            frame["x"].to_list(),
            ["101", "0.3", "7", "TRUE", "FALSE", "007", None],
        )

    def test_a_value_that_fits_its_column_is_never_left_blank(self) -> None:
        """P5: a blank changes the total, so every blank has to be in the note."""

        values = (
            *(2024, 3.5, -7, 10120315, "1,234.5", "(500)", "12%", "2024", "$5"),
            *(True, "yes", "N", "TRUE"),
            *("2025-01-05", "31-12-2024", "5 Jan 2025", "2025-01-05 10:30"),
            *("pending", "#N/A", "14a", "02104", _LONG_ID, "Jan 2025", "2024 Q1"),
        )
        for kind, data_type in (
            (ProfiledDataType.NUMBER, PlanDataType.DECIMAL),
            (ProfiledDataType.DATE, PlanDataType.DATE),
            (ProfiledDataType.BOOLEAN, PlanDataType.BOOLEAN),
        ):
            column = PlanColumn(key="x", label="Sales", data_type=data_type)
            for value in values:
                with self.subTest(kind=kind.value, value=value):
                    (loaded,) = staging.build_frame(
                        (column,), [{"x": value}], odd_columns={"x"}
                    )["x"].to_list()

                    self.assertEqual(
                        loaded is not None,
                        fits_type(observe_value(value, label="Sales"), kind),
                    )


class PlannedTypeTests(unittest.IsolatedAsyncioTestCase):
    """A column is a number where the plan needs one, and text everywhere else."""

    sheet = _prepare(
        ("Room", "Sales", "Costs", "Paid"),
        (101, 100, 20, "Yes"),
        ("14a", "pending", 20, "Maybe"),
        (103, 90, "unknown", "No"),
        (104, 1050, 20, "Yes"),
    )

    async def _plan(self, *steps: dict[str, Any]) -> PlanningExecutionResult:
        """Plan with a model that replies with these steps, one after the other."""

        (dataset,) = self.sheet.context.input_datasets
        aliases = [dataset.alias, *(f"result_{index}" for index in range(len(steps)))]
        reply = {
            "intent": "What the question asks for.",
            "assumptions": [],
            "steps": [
                {
                    "expected_schema": [
                        column.model_dump(mode="json") for column in dataset.columns
                    ],
                    **step,
                    "step_id": f"step_{index}",
                    "executor": "native",
                    "input_alias": aliases[index],
                    "output_alias": aliases[index + 1],
                    "estimate": {"rows_scanned": 4, "duration_seconds": 1},
                }
                for index, step in enumerate(steps)
            ],
            "write_intents": [],
            "expected_artifacts": [],
        }

        class Model:
            async def ainvoke(self, messages: Any, **_settings: object) -> object:
                self.asked = json.loads(messages[-1].content)
                return reply

        class Builder:
            def build(_self, **_request: object) -> PlanningContext:
                return self.sheet.context

        self.repository = _PlanningRepository()
        self.service = AnalysisPlanningService(
            repository=self.repository,
            state_machine=object(),
            context_builder=Builder(),
            planner=TypedAnalysisPlanner(Model()),
        )
        return await self._create_plan()

    async def _create_plan(self) -> PlanningExecutionResult:
        return await self.service.create_plan(
            run=_run(),
            dataset_handles=(),
            requirements=self.sheet.context.requirements,
            profiles=object(),
            normalization=object(),
        )

    def _column(self, label: str) -> dict[str, Any]:
        return {"kind": "column_ref", "column_key": self.sheet.key(label)}

    def _compare(self, label: str, operator: str, value: Any) -> dict[str, Any]:
        data_type = "string" if isinstance(value, str) else "integer"
        return {
            "kind": "filter_rows",
            "predicate": {
                "kind": "compare",
                "operator": operator,
                "left": self._column(label),
                "right": {"kind": "literal", "value": value, "data_type": data_type},
            },
        }

    def _total(self, label: str, *, per: str | None = None) -> dict[str, Any]:
        group = [self.sheet.key(per)] if per else []
        total = {"key": "total", "label": "Total", "data_type": "integer"}
        return {
            "kind": "aggregate",
            "group_by": group,
            "metrics": [
                {
                    "input_column_key": self.sheet.key(label),
                    "function": "sum",
                    "output_column": total,
                }
            ],
            "expected_schema": [
                *({"key": key, "label": "Room", "data_type": "string"} for key in group),
                total,
            ],
        }

    def _sorted_by(self, label: str) -> dict[str, Any]:
        key = {"column_key": self.sheet.key(label), "direction": "descending"}
        return {"kind": "sort_rows", "keys": [key]}

    def _highest(self, label: str, *, per: str | None = None) -> dict[str, Any]:
        return {
            "kind": "top_rows",
            "order_by": self._sorted_by(label)["keys"],
            "limit": 1,
            "group_by": [self.sheet.key(per)] if per else [],
        }

    def _profit(self) -> dict[str, Any]:
        return {
            "kind": "derive_column",
            "expression": {
                "kind": "binary",
                "operator": "subtract",
                "left": self._column("Sales"),
                "right": self._column("Costs"),
            },
            "output_column": {"key": "profit", "label": "Profit", "data_type": "integer"},
        }

    async def test_a_column_is_a_number_where_the_plan_needs_one(self) -> None:
        cast = {
            "kind": "derive_column",
            "expression": {
                "kind": "cast",
                "expression": self._column("Sales"),
                "target_type": "integer",
            },
            "output_column": {"key": "n", "label": "N", "data_type": "integer"},
        }
        for name, steps, numbers in (
            ("a list", [self._compare("Sales", "equal", "pending")], set()),
            ("a total", [self._total("Sales")], {"Sales"}),
            ("a total per room", [self._total("Sales", per="Room")], {"Sales"}),
            (
                "rooms in order",
                [self._total("Sales", per="Room"), self._sorted_by("Room")],
                {"Sales"},
            ),
            ("in order", [self._sorted_by("Sales")], {"Sales"}),
            ("the highest", [self._highest("Sales")], {"Sales"}),
            ("the highest per room", [self._highest("Sales", per="Room")], {"Sales"}),
            ("over 100", [self._compare("Sales", "greater_than", 100)], {"Sales"}),
            ("two columns that need each other", [self._profit()], {"Sales", "Costs"}),
            ("turned into numbers", [cast], {"Sales"}),
            (
                "found and sorted",
                [self._compare("Sales", "equal", "pending"), self._sorted_by("Sales")],
                set(),
            ),
            (
                "without the word",
                [self._compare("Sales", "not_equal", "pending"), self._total("Sales")],
                {"Sales"},
            ),
        ):
            with self.subTest(name):
                result = await self._plan(*steps)

                self.assertIsNotNone(result.plan)
                (dataset,) = result.plan.input_datasets
                self.assertEqual(
                    {
                        column.label
                        for column in dataset.columns
                        if column.data_type is not PlanDataType.STRING
                    },
                    numbers,
                )

    async def test_leaving_out_a_word_leaves_out_the_empty_cells(self) -> None:
        kept, _total = (
            await self._plan(
                self._compare("Sales", "not_equal", "pending"),
                self._total("Sales"),
            )
        ).plan.steps

        self.assertEqual(kept.predicate.kind, "null_check")
        self.assertEqual(kept.predicate.operator, "is_not_null")

        # In a list, only the word itself is left out.
        (kept,) = (
            await self._plan(self._compare("Sales", "not_equal", "pending"))
        ).plan.steps
        self.assertEqual(kept.predicate.kind, "compare")

    async def test_the_note_names_only_what_the_plan_calculates_with(self) -> None:
        for name, steps, notes in (
            ("a list", [self._compare("Sales", "equal", "pending")], []),
            (
                "a total",
                [self._total("Sales", per="Room")],
                ['"pending" in B3 isn\'t a number, so it counts as an empty cell.'],
            ),
            (
                "two columns",
                [self._profit()],
                [
                    '2 cells in "Sales" and "Costs" aren\'t numbers, such as '
                    '"pending" in B3. They count as empty cells.'
                ],
            ),
        ):
            with self.subTest(name):
                result = await self._plan(*steps)

                self.assertEqual([note.message for note in result.warnings], notes)

    async def test_the_same_question_again_uses_the_stored_plan(self) -> None:
        first = await self._plan(self._total("Sales", per="Room"))
        again = await self._create_plan()

        self.assertIs(again.plan, first.plan)

    def test_the_planner_hears_about_the_words(self) -> None:
        columns = {
            column.label: column
            for column in self.sheet.context.dataset_summaries[0].columns
        }

        self.assertEqual(
            columns["Sales"].odd_cells,
            OddCells(count=1, examples=("pending",), first_cell="B3"),
        )
        self.assertEqual(columns["Sales"].data_type, PlanDataType.INTEGER)

    def test_private_words_stay_private(self) -> None:
        sheet = _prepare(
            ("Region", "Sales"),
            ("North", 100),
            ("South", "ask jan@example.com"),
            ("East", 90),
        )

        (_, sales) = sheet.context.dataset_summaries[0].columns
        self.assertEqual(sales.odd_cells, OddCells(count=1, first_cell="B3"))
        self.assertNotIn("jan@", sheet.context.model_dump_json())


class NoteTests(unittest.TestCase):
    def test_every_way_to_say_it(self) -> None:
        one = OddCells(count=1, examples=("pending",), first_cell="C5")
        more = OddCells(count=1200, examples=("x", "y"), first_cell="D9")
        numbers, dates = ("a number", "numbers"), ("a date", "dates")
        for kind, columns, message in (
            (
                numbers,
                [("Sales", one)],
                '"pending" in C5 isn\'t a number, so it counts as an empty cell.',
            ),
            (
                dates,
                [("Start", more)],
                '1,200 cells in "Start" aren\'t dates, such as "x" in D9. '
                "They count as empty cells.",
            ),
            (
                numbers,
                [("Sales", one), ("Costs", more), ("Tax", one), ("Fee", one)],
                '1,203 cells in "Sales", "Costs" and 2 other columns aren\'t numbers, '
                'such as "pending" in C5. They count as empty cells.',
            ),
            # A PDF has no cells, and a private text isn't repeated.
            (
                numbers,
                [("Sales", OddCells(count=1, examples=("n.m.",)))],
                '"n.m." in "Sales" isn\'t a number, so it counts as an empty cell.',
            ),
            (
                numbers,
                [("Sales", OddCells(count=1, first_cell="C5"))],
                "C5 isn't a number, so it counts as an empty cell.",
            ),
            (
                numbers,
                [("Sales", OddCells(count=2))],
                '2 cells in "Sales" aren\'t numbers. They count as empty cells.',
            ),
        ):
            with self.subTest(message):
                self.assertEqual(_odd_cells_message(kind, columns), message)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
