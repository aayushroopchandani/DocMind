"""Ask the whole backend questions about a sheet in a test, the way the page does.

It uses the real app, planner setup, cleaning, calculation and MongoDB (see
tests/temporary_mongodb.py). Two things are replaced, so nothing here costs money or
leaves this computer: the AI replies come from a small local server, and uploaded
files stay in memory.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any
from uuid import uuid4

from pymongo import MongoClient

from scripts.data_analysis_agent.runtime.models import (
    WorkbookRangeSnapshot,
    canonical_snapshot_hash,
)
from tests.temporary_mongodb import temporary_mongodb_uri


_BACKEND = Path(__file__).resolve().parents[1]
_INTERNAL_SECRET = "test-only"
_QUESTIONS = "WHOLE_BACKEND_QUESTIONS"

# What the model answers, or the HTTP status that refuses the call.
Reply = Callable[[dict[str, Any]], dict[str, Any] | int]


class ScriptedModels:
    """Stands in for OpenRouter: fixed replies, from this computer, for free."""

    def __init__(self, reply: Reply) -> None:
        requests: list[dict[str, Any]] = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                size = int(self.headers["Content-Length"])
                request = json.loads(self.rfile.read(size))
                requests.append(request)
                text = request["messages"][-1]["content"]
                answer = reply(
                    json.loads(text) if text.startswith("{") else {"text": text}
                )
                if isinstance(answer, int):
                    self._send(answer, {"error": {"message": "No.", "code": answer}})
                    return
                self._send(
                    200,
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
                                    "content": json.dumps(answer),
                                },
                            }
                        ],
                        "usage": {
                            "prompt_tokens": 10,
                            "completion_tokens": 5,
                            "total_tokens": 15,
                        },
                    },
                )

            def _send(self, status: int, content: dict[str, Any]) -> None:
                body = json.dumps(content).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: object) -> None:
                return None

        self.requests = requests
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self._server.server_port}/v1"

    def __enter__(self) -> "ScriptedModels":
        Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()


def run_apart(function: Callable[[], None], *, seconds: int, **settings: str) -> Any:
    """Run a function of a test file in its own process; return what it prints.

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
    name = function.__name__
    try:
        finished = subprocess.run(
            [
                sys.executable,
                "-c",
                f"from {function.__module__} import {name} as f; f()",
            ],
            cwd=_BACKEND,
            env=environment,
            capture_output=True,
            text=True,
            timeout=seconds,
        )
    except subprocess.TimeoutExpired:
        raise AssertionError(f"{name} was still busy after {seconds} seconds") from None
    if finished.returncode != 0:
        raise AssertionError(f"{name} failed:\n{finished.stderr[-3_000:]}")
    return json.loads(finished.stdout.strip().splitlines()[-1])


@dataclass(frozen=True)
class Question:
    text: str
    # The first row holds the column names. A cell can also be a value with its number
    # format, such as (200, "€#,##0") for a cell that shows €200.
    sheet: Sequence[Sequence[Any]]
    mode: str = "ask"
    # A date arrives as Excel stores it, a count of days, so the page marks it.
    date_columns: Sequence[str] = ()
    # Questions with the same name are about the same workbook, and are asked in turn.
    workbook: str | None = None
    worksheet_id: str = "sheet-1"
    worksheet_name: str = "Sheet1"
    # The page counts every change in the workbook. Loading it counts as well.
    client_revision: int = 1
    # The page uploads a big sheet before it asks the question.
    upload_first: bool = False
    # Press the Approve button if the plan has to wait for it.
    approve: bool = False
    # The name of an earlier question about the same workbook. This one is asked as a
    # follow-up to its answer. Any other text is sent as it is, as the id of a run.
    follows: str | None = None
    # More to read once the answer is there, such as "/execution/rows?limit=5".
    also_read: Sequence[str] = ()
    # Who asks, and in which workspace.
    user: str = "user-1"
    workspace_id: str = "workspace-1"


def ask_the_backend(
    questions: Mapping[str, Question],
    reply: Reply,
    *,
    sent: list[dict[str, Any]] | None = None,
    **settings: str,
) -> dict[str, dict[str, Any]]:
    """Ask the questions, two at a time; return each run and its result.

    `sent` gets every request that reached the AI, whole, in the order they came.
    """

    address = temporary_mongodb_uri()
    database = f"docmind_whole_backend_test_{uuid4().hex}"
    with (
        MongoClient(address) as client,
        tempfile.TemporaryDirectory() as folder,
        ScriptedModels(reply) as models,
    ):
        # A file, because a big sheet doesn't fit in a setting.
        questions_file = Path(folder, "questions.json")
        names = list(questions)
        questions_file.write_text(
            json.dumps(
                [
                    # The other process knows a question by its place in the list.
                    {
                        **asdict(question),
                        "follows": (
                            str(names.index(question.follows))
                            if question.follows in names
                            else question.follows
                        ),
                    }
                    for question in questions.values()
                ]
            )
        )
        try:
            answers = run_apart(
                _answer_questions,
                seconds=60 + 20 * len(questions),
                MONGODB_URI=address,
                MONGODB_DB_NAME=database,
                OPENROUTER_BASE_URL=models.address,
                INTERNAL_API_SECRET=_INTERNAL_SECRET,
                CLOUDINARY_CLOUD_NAME="test-only",
                CLOUDINARY_API_KEY="test-only",
                CLOUDINARY_API_SECRET="test-only",
                QDRANT_PATH=str(Path(folder, "qdrant")),
                ANALYSIS_WORKER_POLL_SECONDS="0.1",
                **{_QUESTIONS: str(questions_file)},
                **settings,
            )
        finally:
            client.drop_database(database)
            if sent is not None:
                sent.extend(models.requests)
    return dict(zip(questions, answers, strict=True))


def rows_of(answer: dict[str, Any]) -> list[list[Any]]:
    """Return the rows of the finished table, or fail with what happened instead."""

    if "refused" in answer:
        raise AssertionError(f"the question was refused: {answer['refused']}")
    run = answer["run"]
    if (run["status"], run["errors_summary"]) != ("succeeded", []):
        raise AssertionError(
            f"no answer: {run['status']}, {run['outcome']}, "
            f"{run['errors_summary']}, {run['warnings_summary']}"
        )
    preview = answer["result"]["preview"]
    return [[row[key] for key in preview["columns"]] for row in preview["rows"]]


def read_of(answer: dict[str, Any], address: str) -> tuple[int, dict[str, str], bytes]:
    """Return what came back for one of a question's `also_read` addresses."""

    came = answer["read"][address]
    return came["status"], came["headers"], base64.b64decode(came["content"])


def notes_of(answer: dict[str, Any]) -> dict[str, str]:
    """Return the run's warnings, by their code."""

    return {
        item["code"]: item["message"] for item in answer["run"]["warnings_summary"]
    }


def sentence_of(preview: Mapping[str, Any]) -> str:
    """Return the sentence above the table, with its values as the page writes them."""

    return "".join(
        _as_shown(part["value"], part["data_type"])
        for part in preview.get("sentence", ())
    )


def _as_shown(value: Any, data_type: str | None) -> str:
    """Do what `formatValue` in the page's result-preview.ts does."""

    if isinstance(value, bool):
        return str(value).lower()
    if data_type == "date":
        day = date.fromisoformat(value)
        return f"{day:%b} {day.day}, {day.year}"
    if data_type == "period" and re.fullmatch(r"\d{4}-\d\d", value):
        return f"{date.fromisoformat(f'{value}-01'):%b %Y}"
    if data_type == "period" and value.startswith("month-"):
        return f"{date(2000, int(value.removeprefix('month-')), 1):%B}"
    if isinstance(value, str):
        return value
    if data_type == "currency":
        return f"{value:,.2f}"
    number = f"{value:,.6f}".rstrip("0").rstrip(".")
    return f"{number}%" if data_type == "percentage" else number


def snapshot_from_the_page(question: Question) -> WorkbookRangeSnapshot:
    cells = [
        [cell if isinstance(cell, (list, tuple)) else (cell, None) for cell in row]
        for row in question.sheet
    ]
    sheet = [[value for value, _ in row] for row in cells]
    names, *data = sheet
    rows, width = len(sheet), len(names)
    # The page only takes the first row for the header if every cell has a name.
    has_header = None not in names and len(set(names)) == width

    def kind(name: str | None, value: Any) -> str:
        if value is None:
            return "blank"
        if isinstance(value, str):
            return "error" if value.startswith("#") else "string"
        return "date" if name in question.date_columns else "number"

    return WorkbookRangeSnapshot(
        range_a1=f"A1:{chr(64 + width)}{rows}",
        values=sheet,
        formulas=[[None] * width for _ in range(rows)],
        cell_types=[
            [kind(None, name) for name in names],
            *([kind(name, value) for name, value in zip(names, row)] for row in data),
        ],
        number_formats=[
            [None] * width,
            *(
                [
                    "yyyy-mm-dd" if name in question.date_columns else number_format
                    for name, (_, number_format) in zip(names, row)
                ]
                for row in cells[1:]
            ),
        ],
        column_headers=names if has_header else (),
        header_row_index=0 if has_header else None,
        row_count=rows,
        column_count=width,
    )


def _request_from_the_page(
    question: Question,
    workbook: str,
    snapshot: WorkbookRangeSnapshot,
    uploaded_version: str | None,
    follows_run_id: str | None = None,
) -> dict[str, Any]:
    return {
        # The page only sends this for a follow-up question.
        **({"follows_run_id": follows_run_id} if follows_run_id else {}),
        "request_version": "1",
        "workspace_id": question.workspace_id,
        "mode": question.mode,
        "privacy_mode": "standard",
        "prompt": question.text,
        "active_artifact": {
            "client_artifact_id": workbook,
            "artifact_type": "spreadsheet",
            "name": "Sales 2025",
        },
        "spreadsheet_context": {
            "workbook_id": workbook,
            "workbook_name": "Sales 2025",
            "client_revision": question.client_revision,
            "worksheet_id": question.worksheet_id,
            "worksheet_name": question.worksheet_name,
            "selected_range": None,
            "used_range": snapshot.range_a1,
            "snapshot_range": snapshot.range_a1,
            "snapshot_hash": canonical_snapshot_hash(snapshot),
            "snapshot": (
                None if uploaded_version else snapshot.model_dump(mode="json")
            ),
            "snapshot_artifact_version_id": uploaded_version,
            "locale": "en-US",
            "timezone": "UTC",
            "captured_at": datetime.now(timezone.utc).isoformat(),
        },
        "selected_document_ids": [],
        "client_capabilities": {"sse": True},
    }


def _answer_questions() -> None:
    """Start the real app in this process, ask the questions, print the answers."""

    from fastapi.testclient import TestClient

    import main
    from scripts.data_analysis_agent.analysis.repositories import datasets
    from scripts.data_analysis_agent.runtime import bootstrap
    from scripts.migrate_phase8_indexes import _migrate
    from tests.test_data_analysis_artifact_storage import InMemoryBlobStore

    if asyncio.run(_migrate()) != 0:
        raise SystemExit("the index update failed")
    # Uploaded files are the one thing that is kept in memory.
    files = InMemoryBlobStore()
    for module in (bootstrap, datasets):
        module.CloudinaryArtifactBlobStore = lambda _config: files

    questions_file = Path(os.environ[_QUESTIONS])
    questions = [Question(**item) for item in json.loads(questions_file.read_text())]
    headers = {"x-user-id": "user-1", "x-internal-secret": _INTERNAL_SECRET}
    by_workbook: defaultdict[str, list[int]] = defaultdict(list)
    for number, question in enumerate(questions):
        by_workbook[question.workbook or f"workbook-{number}"].append(number)
    answers: dict[int, dict[str, Any]] = {}
    with (
        TestClient(main.app, headers=headers) as page,
        ThreadPoolExecutor(max_workers=2) as pool,
    ):

        def ask(workbook: str) -> None:
            for number in by_workbook[workbook]:
                question = questions[number]
                follows_run_id = question.follows
                if follows_run_id and follows_run_id.isdecimal():
                    follows_run_id = answers[int(follows_run_id)]["run"]["run_id"]
                answers[number] = _answer(
                    _PageOf(page, question.user),
                    question,
                    workbook,
                    follows_run_id=follows_run_id,
                )

        # Going through the results also raises what went wrong in a thread.
        for _ in pool.map(ask, by_workbook):
            pass
    print(json.dumps([answers[number] for number in range(len(questions))]))


class _PageOf:
    """The page of one user: every request says who is signed in."""

    def __init__(self, page: Any, user: str) -> None:
        self._page = page
        self._user = user

    def get(self, address: str, **more: Any) -> Any:
        return self._page.get(address, **self._signed_in(more))

    def post(self, address: str, **more: Any) -> Any:
        return self._page.post(address, **self._signed_in(more))

    def _signed_in(self, more: dict[str, Any]) -> dict[str, Any]:
        return {**more, "headers": {**more.get("headers", {}), "x-user-id": self._user}}


def _upload_from_the_page(
    page: Any,
    question: Question,
    workbook: str,
    snapshot: WorkbookRangeSnapshot,
) -> Any:
    """Do what `uploadWorkbookSnapshot` in the page's analysis-api.ts does."""

    snapshot_hash = canonical_snapshot_hash(snapshot)
    return page.post(
        "/analysis/artifacts",
        headers={"idempotency-key": f"snapshot-{snapshot_hash}"},
        data={
            "workspace_id": question.workspace_id,
            "artifact_id": workbook,
            "artifact_type": "spreadsheet",
            "artifact_name": "Sales 2025",
            "workbook_id": workbook,
            "worksheet_id": question.worksheet_id,
            "snapshot_range": snapshot.range_a1,
            "snapshot_hash": snapshot_hash,
            "client_revision": str(question.client_revision),
        },
        files={
            "file": (
                "workbook-range.json",
                snapshot.model_dump_json(),
                "application/json",
            )
        },
    )


def _answer(
    page: Any,
    question: Question,
    workbook: str,
    *,
    follows_run_id: str | None = None,
) -> dict[str, Any]:
    snapshot = snapshot_from_the_page(question)
    uploaded_version = None
    if question.upload_first:
        uploaded = _upload_from_the_page(page, question, workbook, snapshot)
        if uploaded.is_error:
            return {"refused": f"{uploaded.status_code}, {uploaded.json()['detail']}"}
        uploaded_version = uploaded.json()["version_id"]
    created = page.post(
        "/analysis/runs",
        json=_request_from_the_page(
            question,
            workbook,
            snapshot,
            uploaded_version,
            follows_run_id,
        ),
        headers={"idempotency-key": str(uuid4())},
    )
    if created.is_error:
        return {"refused": f"{created.status_code}, {created.json()['detail']}"}
    address = f"/analysis/runs/{created.json()['run']['run_id']}"
    run = _wait_for(page, address)
    plan = page.get(f"{address}/plan").json().get("plan")
    if question.approve and run["outcome"] == "plan_ready":
        decision = {
            "approval_type": "plan",
            "plan_id": plan["plan_id"],
            "plan_revision": plan["revision"],
            "plan_hash": plan["plan_hash"],
            "input_signature": plan["input_signature"],
            # Only a plan that writes in the sheet needs the sheet's version.
            "workbook_guards": [
                {
                    "workbook_id": workbook,
                    "worksheet_id": question.worksheet_id,
                    "workbook_revision": question.client_revision,
                    "snapshot_hash": canonical_snapshot_hash(snapshot),
                }
                for _ in plan["write_intents"][:1]
            ],
            "decision_id": str(uuid4()),
        }
        page.post(f"{address}/approve", json=decision).raise_for_status()
        run = _wait_for(page, address)
        # The page can send the same click twice, and later than the calculation.
        page.post(f"{address}/approve", json=decision).raise_for_status()
    return {
        "run": run,
        "plan": plan,
        "execution": page.get(f"{address}/execution").json().get("execution"),
        "result": page.get(f"{address}/execution/preview").json(),
        # The page asks for the chart on its own, after the table.
        "chart": page.get(f"{address}/execution/chart").json(),
        "read": {
            more: _what_came(page.get(f"{address}{more}"))
            for more in question.also_read
        },
    }


def _what_came(response: Any) -> dict[str, Any]:
    """Return a reply so that it fits in JSON. A file can be anything."""

    return {
        "status": response.status_code,
        "headers": dict(response.headers),
        "content": base64.b64encode(response.content).decode("ascii"),
    }


def _wait_for(page: Any, address: str) -> dict[str, Any]:
    """Return the run once it is finished, or once it waits for the user."""

    deadline = time.monotonic() + 40
    while True:
        run = page.get(address).json()
        queued = run["outcome"] == "queued_for_execution"
        busy = run["status"] in {"created", "active"} or queued
        if not busy or time.monotonic() > deadline:
            return run
        time.sleep(0.1)
