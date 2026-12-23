"""Every feature must use an AI model that still exists.

OpenRouter retired ``google/gemini-2.5-flash``, which stopped PDF chat answers,
topic quizzes, PDF summaries and the data-analysis planner. The suite stayed
green, because no test calls a real model.

Set ``CHECK_LIVE_MODELS=1`` to also compare the models named in the code with
OpenRouter's public list. That needs internet access, but no API key and no paid
call.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

import httpx

from config.settings import settings


_BACKEND = Path(__file__).resolve().parents[1]
_SOURCE_FOLDERS = ("apis", "config", "db", "scripts", "services", "utils")
_MODEL_NAME = re.compile(r"""["'](google/gemini-[\w.-]+)["']""")
_RETIRED_MODELS = frozenset({"google/gemini-2.5-flash"})
_MODEL_SETTINGS = frozenset(
    {
        "MAIN_LLM_MODEL",
        "SUMMARY_MODEL",
        "DATA_ANALYSIS_PLANNER_MODEL",
        "DATA_ANALYSIS_REQUIREMENTS_MODEL",
        "DATA_ANALYSIS_AMBIGUITY_MODEL",
    }
)

_PRINT_MODELS = """
import json
from scripts.chat_with_pdf import get_main_llm
from scripts.data_analysis_agent.runtime.integration import (
    phase7_model_versions,
)
from scripts.data_analysis_agent.runtime.planning.planner import (
    planning_model_name,
)
from scripts.intention_pipelines.quiz_pipeline.topic_based import (
    _get_topic_quiz_llm,
)
from scripts.intention_pipelines.summarization_pipeline import (
    level1_pdf_with_outline as summary,
)

print(json.dumps({
    "chat": get_main_llm().model_name,
    "topic quiz": _get_topic_quiz_llm().first.bound.model_name,
    "summary": summary.get_summary_llm().model_name,
    "streamed summary": summary.get_streaming_summary_llm().model_name,
    "planner": planning_model_name(),
    "requirements": phase7_model_versions()["requirements"],
    "ambiguity": phase7_model_versions()["ambiguity_resolution"],
}))
"""


def _models_in_use(**model_settings: str) -> dict[str, str]:
    """Return the model behind each feature under the given settings.

    Settings are read once, at import, so this needs a fresh interpreter. A
    developer's own ``.env`` is left out of it.
    """

    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in _MODEL_SETTINGS
    }
    environment.update(
        model_settings,
        OPENROUTER_API_KEY="test-key",
        PYTHON_DOTENV_DISABLED="1",
    )
    result = subprocess.run(
        [sys.executable, "-c", _PRINT_MODELS],
        cwd=_BACKEND,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr[-2000:])
    return json.loads(result.stdout.splitlines()[-1])


def _models_named_in_code() -> dict[str, list[str]]:
    """Return every Gemini model in the backend, with the places that name it."""

    places: dict[str, list[str]] = {}
    for folder in _SOURCE_FOLDERS:
        for path in sorted((_BACKEND / folder).rglob("*.py")):
            lines = path.read_text(encoding="utf-8").splitlines()
            for number, line in enumerate(lines, start=1):
                for model in _MODEL_NAME.findall(line):
                    places.setdefault(model, []).append(
                        f"{path.relative_to(_BACKEND)}:{number}"
                    )
    return places


class MainModelSettingTests(unittest.TestCase):
    """One setting has to be enough to replace a retired model everywhere."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.models = _models_in_use(MAIN_LLM_MODEL="test/main")

    def test_pdf_chat_answers_use_the_main_model(self) -> None:
        self.assertEqual(self.models["chat"], "test/main")

    def test_topic_quizzes_use_the_main_model(self) -> None:
        self.assertEqual(self.models["topic quiz"], "test/main")

    def test_pdf_summaries_use_the_main_model(self) -> None:
        self.assertEqual(self.models["summary"], "test/main")
        self.assertEqual(self.models["streamed summary"], "test/main")

    def test_the_analysis_agent_uses_the_main_model(self) -> None:
        for step in ("planner", "requirements", "ambiguity"):
            self.assertEqual(self.models[step], "test/main")

    def test_summaries_and_the_agent_can_still_use_their_own_model(self) -> None:
        models = _models_in_use(
            MAIN_LLM_MODEL="test/main",
            SUMMARY_MODEL="test/summary",
            DATA_ANALYSIS_PLANNER_MODEL="test/planner",
            DATA_ANALYSIS_REQUIREMENTS_MODEL="test/requirements",
            DATA_ANALYSIS_AMBIGUITY_MODEL="test/ambiguity",
        )

        self.assertEqual(
            models,
            {
                "chat": "test/main",
                "topic quiz": "test/main",
                "summary": "test/summary",
                "streamed summary": "test/summary",
                "planner": "test/planner",
                "requirements": "test/requirements",
                "ambiguity": "test/ambiguity",
            },
        )


class AvailableModelTests(unittest.TestCase):
    def test_no_code_names_a_retired_model(self) -> None:
        named = _models_named_in_code()

        self.assertTrue(named, "the search found no model names at all")
        self.assertEqual(
            {model: named[model] for model in _RETIRED_MODELS & named.keys()},
            {},
        )

    @unittest.skipUnless(
        os.getenv("CHECK_LIVE_MODELS") == "1",
        "CHECK_LIVE_MODELS is not set",
    )
    def test_openrouter_still_offers_every_model(self) -> None:
        response = httpx.get("https://openrouter.ai/api/v1/models", timeout=30)
        response.raise_for_status()
        retires = {
            model["id"]: model.get("expiration_date")
            for model in response.json()["data"]
        }
        next_month = date.today() + timedelta(days=30)

        for model in sorted({*_models_named_in_code(), settings.main_llm_model}):
            with self.subTest(model=model):
                self.assertIn(model, retires, "OpenRouter has retired this model")
                if retires[model]:
                    self.assertGreater(
                        date.fromisoformat(retires[model][:10]),
                        next_month,
                        "OpenRouter retires this model within 30 days",
                    )


if __name__ == "__main__":
    unittest.main()
