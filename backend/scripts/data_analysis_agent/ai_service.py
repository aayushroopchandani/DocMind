"""Ask an AI model, and be patient while the service is busy.

OpenRouter sometimes refuses calls for a few seconds, mostly when several questions run
at once. The agent used to go on without the answer and guess what the question meant,
so the user was told that the question was unclear.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from time import monotonic
from typing import TypeVar

from openai import APIConnectionError, APIStatusError

from config.settings import settings


AI_SERVICE_BUSY = "ai_service_busy"
AI_SERVICE_REFUSED = "ai_service_refused"

logger = logging.getLogger(__name__)
T = TypeVar("T")

_FIRST_PAUSE_SECONDS = 1.0
_LONGEST_PAUSE_SECONDS = 8.0


class AIServiceError(RuntimeError):
    """The AI service gave no answer. The message is meant for the user."""

    def __init__(self, status: int) -> None:
        self.retryable = _is_busy(status)
        self.code = AI_SERVICE_BUSY if self.retryable else AI_SERVICE_REFUSED
        super().__init__(
            "The AI service is busy right now. Please try again in a minute."
            if self.retryable
            else f"The AI service refused the request (error {status}). Trying again "
            "won't help: check the AI model and the API key in the backend settings."
        )


async def ask_model(call: Callable[[], Awaitable[T]]) -> T:
    """Make a call, and repeat it for a while if the service is busy.

    A reply that arrives but isn't usable is the caller's own problem, so any other
    error is passed on as it is.
    """

    give_up_at = monotonic() + settings.analysis_ai_busy_wait_seconds
    pause = _FIRST_PAUSE_SECONDS
    while True:
        try:
            return await call()
        except Exception as error:
            status = _status_of(error)
            if status is None:
                raise
            if not _is_busy(status) or monotonic() + pause > give_up_at:
                raise AIServiceError(status) from error
            logger.warning(
                "the AI service is busy (%s); trying again in %g s", status, pause
            )
        await asyncio.sleep(pause)
        pause = min(pause * 2, _LONGEST_PAUSE_SECONDS)


def _status_of(error: Exception) -> int | None:
    """Return the HTTP status of a failed call, or None if the call itself worked."""

    if isinstance(error, APIStatusError):
        return error.status_code
    if isinstance(error, APIConnectionError):
        return 503
    # OpenRouter can also put the error in a reply that looks fine from the outside.
    details = error.args[0] if isinstance(error, ValueError) and error.args else None
    code = details.get("code") if isinstance(details, Mapping) else None
    return code if isinstance(code, int) and code >= 400 else None


def _is_busy(status: int) -> bool:
    return status in {408, 429} or status >= 500


__all__ = [
    "AI_SERVICE_BUSY",
    "AI_SERVICE_REFUSED",
    "AIServiceError",
    "ask_model",
]
