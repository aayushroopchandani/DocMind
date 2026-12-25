"""A question that builds on the answer before it (P23 in docs/known-problems.md).

Each question used to start from zero, so "now only North" had nothing to build on. A
run can now say which answer it follows. It keeps the earlier questions of that thread,
and every step that reads the question gets them together with the new one, in one
line:

    Earlier question: "Compare sales by region" Follow-up question: "now only North"

One text for every step, because many of them read the question: the two AI steps, the
word rules of the first one, the rows that a sheet keeps, and the cache of what a
question needs. A step that only got the last few words would decide without knowing
what "North" is a part of.

The chart rules are the exception. They read one question: the newest one of the thread
that says something about a chart (`question_about_the_chart` in
`execution/results/charts.py`). So "now only North" keeps the line chart that the first
question asked for, and "make it a bar chart" changes it.

The answer is worked out again from the sheet, with a new plan. So it uses the sheet as
it is now, and it never depends on an older result being kept.

A question that follows nothing is passed on exactly as it was written. So nothing
changes for it, and the AI gets the same text as before.
"""

from __future__ import annotations

import re
from collections.abc import Sequence


# How far back a thread is read. Older questions drop out.
MAX_EARLIER_QUESTIONS = 5
# An earlier question is context. A very long one is cut, the new one never is.
MAX_EARLIER_QUESTION_LENGTH = 500

_ONE_EARLIER = "Earlier question: "
# No "oldest first" here: every step reads these words, and "first" is a word that a
# question uses for the rows it wants. The AI's instructions give the order.
_SEVERAL_EARLIER = "Earlier questions: "
_NEW = " Follow-up question: "
_FOLLOW_UP = re.compile(
    rf'^(?:{re.escape(_ONE_EARLIER)}|{re.escape(_SEVERAL_EARLIER)})".*"'
    rf'{re.escape(_NEW)}".*"$',
    re.DOTALL,
)

def earlier_questions(
    followed_question: str,
    before_it: Sequence[str] = (),
) -> tuple[str, ...]:
    """Return the thread that a new question joins, oldest first.

    `followed_question` is the question of the answer that the new one follows, and
    `before_it` are the questions which that one followed itself.
    """

    thread = [_one_line(question) for question in (*before_it, followed_question)]
    return tuple(
        question
        if len(question) <= MAX_EARLIER_QUESTION_LENGTH
        else f"{question[:MAX_EARLIER_QUESTION_LENGTH].rstrip()}…"
        for question in thread[-MAX_EARLIER_QUESTIONS:]
        if question
    )


def question_in_full(question: str, earlier: Sequence[str] = ()) -> str:
    """Return the question as every step reads it, with the ones that it follows."""

    if not earlier:
        return question
    quoted = "; ".join(f'"{item}"' for item in earlier)
    start = _ONE_EARLIER if len(earlier) == 1 else _SEVERAL_EARLIER
    return f'{start}{quoted}{_NEW}"{_one_line(question)}"'


def is_follow_up(question: str) -> bool:
    """Return whether this is a text that `question_in_full` wrote for a follow-up."""

    return _FOLLOW_UP.match(question) is not None


def for_a_follow_up(question: str, instructions: str) -> str:
    """Return an AI step's instructions for a follow-up question, or "" for any other.

    They come after the instructions that every question gets. So a question that
    follows nothing is sent with exactly the text that it had before.
    """

    return f"\n\n{instructions}" if is_follow_up(question) else ""


def _one_line(text: str) -> str:
    return " ".join(text.split())


__all__ = [
    "MAX_EARLIER_QUESTIONS",
    "MAX_EARLIER_QUESTION_LENGTH",
    "earlier_questions",
    "for_a_follow_up",
    "is_follow_up",
    "question_in_full",
]
