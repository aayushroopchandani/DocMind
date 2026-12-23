"""Ask the whole backend questions about a sheet in a test, the way the page does.

It uses the real app, planner setup, cleaning, calculation and MongoDB (see
tests/temporary_mongodb.py). Two things are replaced, so nothing here costs money or
leaves this computer: the AI replies come from a small local server, and uploaded
files stay in memory.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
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

Reply = Callable[[dict[str, Any]], dict[str, Any]]


class ScriptedModels:
    """Stands in for OpenRouter: fixed replies, from this computer, for free."""

    def __init__(self, reply: Reply) -> None:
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
    # The first row holds the column names.
    sheet: Sequence[Sequence[Any]]
    mode: str = "ask"
    # A date arrives as Excel stores it, a count of days, so the page marks it.
    date_columns: Sequence[str] = ()


def ask_the_backend(
    questions: Mapping[str, Question],
    reply: Reply,
) -> dict[str, dict[str, Any]]:
    """Ask the questions one after the other; return each run and its result."""

    address = temporary_mongodb_uri()
    database = f"docmind_whole_backend_test_{uuid4().hex}"
    with (
        MongoClient(address) as client,
        tempfile.TemporaryDirectory() as folder,
        ScriptedModels(reply) as models,
    ):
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
                QDRANT_PATH=folder,
                **{_QUESTIONS: json.dumps([asdict(q) for q in questions.values()])},
            )
        finally:
            client.drop_database(database)
    return dict(zip(questions, answers, strict=True))


def rows_of(answer: dict[str, Any]) -> list[list[Any]]:
    """Return the rows of the finished table, or fail with what happened instead."""

    run = answer["run"]
    if (run["status"], run["errors_summary"]) != ("succeeded", []):
        raise AssertionError(
            f"no answer: {run['status']}, {run['outcome']}, "
            f"{run['errors_summary']}, {run['warnings_summary']}"
        )
    return [list(row.values()) for row in answer["result"]["preview"]["rows"]]


def notes_of(answer: dict[str, Any]) -> dict[str, str]:
    """Return the run's warnings, by their code."""

    return {
        item["code"]: item["message"] for item in answer["run"]["warnings_summary"]
    }


def _request_from_the_page(question: Question, workbook: str) -> dict[str, Any]:
    names, *data = question.sheet
    rows, width = len(question.sheet), len(names)
    # The page only takes the first row for the header if every cell has a name.
    has_header = None not in names and len(set(names)) == width

    def kind(name: str | None, value: Any) -> str:
        if value is None:
            return "blank"
        if isinstance(value, str):
            return "error" if value.startswith("#") else "string"
        return "date" if name in question.date_columns else "number"

    snapshot = WorkbookRangeSnapshot(
        range_a1=f"A1:{chr(64 + width)}{rows}",
        values=question.sheet,
        formulas=[[None] * width for _ in range(rows)],
        cell_types=[
            [kind(None, name) for name in names],
            *([kind(name, value) for name, value in zip(names, row)] for row in data),
        ],
        number_formats=[
            [None] * width,
            *(
                [
                    "yyyy-mm-dd" if name in question.date_columns else None
                    for name in names
                ]
                for _ in data
            ),
        ],
        column_headers=names if has_header else (),
        header_row_index=0 if has_header else None,
        row_count=rows,
        column_count=width,
    )
    return {
        "request_version": "1",
        "workspace_id": "workspace-1",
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

    questions = [Question(**item) for item in json.loads(os.environ[_QUESTIONS])]
    headers = {"x-user-id": "user-1", "x-internal-secret": _INTERNAL_SECRET}
    with TestClient(main.app, headers=headers) as page:
        # Each question gets a workbook of its own. The same calculation on the
        # same workbook is reused, and then it shows no table yet (P15).
        answers = [
            _answer(page, _request_from_the_page(question, f"workbook-{number}"))
            for number, question in enumerate(questions, start=1)
        ]
    print(json.dumps(answers))


def _answer(page: Any, request: dict[str, Any]) -> dict[str, Any]:
    created = page.post(
        "/analysis/runs",
        json=request,
        headers={"idempotency-key": str(uuid4())},
    )
    created.raise_for_status()
    address = f"/analysis/runs/{created.json()['run']['run_id']}"
    deadline = time.monotonic() + 40
    while True:
        reply = page.get(address).json()
        run = reply.get("run", reply)
        # A run can wait for the user, for example when it can't answer.
        waits_for_user = run["status"] == "waiting" and run["outcome"] != (
            "queued_for_execution"
        )
        if run["status"] not in {"created", "active", "waiting"} or waits_for_user:
            break
        if time.monotonic() > deadline:
            break
        time.sleep(0.1)
    preview = page.get(f"{address}/execution/preview").json()
    return {"run": run, "result": preview}
