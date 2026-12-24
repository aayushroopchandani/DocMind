"""Read numbers the way people write them, such as "$1,200", "5 million" or "1.300,50".

One number alone can't always tell what it means: 1.200 is 1200 in Germany and 1.2 in
England. So the numbers of a column, or of a whole file, have to show it together. These
are P35 and P36 in docs/known-problems.md.
"""

from __future__ import annotations

import re
from collections.abc import Hashable, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from typing import Literal


# What stands before the decimals of a number.
DecimalMark = Literal[",", "."]

_CURRENCIES = {
    "₹": "INR",
    "inr": "INR",
    "$": "USD",
    "us$": "USD",
    "usd": "USD",
    "€": "EUR",
    "eur": "EUR",
    "£": "GBP",
    "gbp": "GBP",
}
CURRENCIES = frozenset(_CURRENCIES.values())
# How many zeros a word stands for.
_ZEROS = {
    "thousand": 3,
    "lakh": 5,
    "million": 6,
    "mn": 6,
    "crore": 7,
    "billion": 9,
    "bn": 9,
}
_ZEROS_IN_A_LETTER = {"k": 3, "m": 6, "b": 9}
# What can stand next to a number.
_NEXT_TO_NUMBER = re.compile(
    r"(?P<currency>us\$|[₹$€£]|(?<![a-z])(?:usd|inr|eur|gbp)(?![a-z]))"
    r"|(?P<percent>%)"
    r"|(?<![a-z])(?:(?P<word>crore|lakh|million|billion|thousand)s?|(?P<short>mn|bn))"
    r"(?![a-z])"
    r"|(?<=\d)\s?(?P<letter>[kmb])(?![a-z])",
    re.IGNORECASE,
)
# In this order: 1,234.5 or 12,34,567.5, then 1.234,5, then 1 234.5, then 1234.5 or 0,5.
_NUMBER = re.compile(
    r"[+-]?\s?(?:"
    r"(?P<commas>[1-9]\d{0,2}(?:,\s?\d{2,3})*,\s?\d{3}(?:\.\d*)?)|"
    r"(?P<dots>[1-9]\d{0,2}(?:(?:\.\d{3}){2,}|(?:\.\d{3})+,\d*))|"
    r"[1-9]\d{0,2}(?:\s\d{3})+(?:[.,]\d*)?|"
    r"\d+(?:[.,]\d*)?|"
    r"[.,]\d+"
    r")"
)
_GROUP_SPACE = re.compile(r"(?<=\d) (?=\d{3})")
_JUST_DIGITS = re.compile(r"[\d.,]+")
_LONGEST_NUMBER = 40
# As a number, 02104 loses its zero, a phone number its plus sign, and a long ID its
# last digits.
_CODE = re.compile(r"[+-]?0\d+|[+-]?\d{16,}|\+\d{8,}")
# Such as 1.200, where the sign can mark the decimals or the thousands.
_UNCLEAR = re.compile(r"[1-9]\d{0,2}[.,]\d{3}")
# Such as 1.300,50 and 1.234.567 and 12,5.
_DECIMAL_COMMA = re.compile(
    r"[1-9]\d{0,2}(?:\.\d{3})+,\d*|[1-9]\d{0,2}(?:\.\d{3}){2,}|\d*,\d+"
)
# Such as 1,300.50 and 1,234,567 and 12.5.
_DECIMAL_POINT = re.compile(
    r"[1-9]\d{0,2}(?:,\d{2,3})*,\d{3}\.\d*|[1-9]\d{0,2}(?:,\d{2,3})+,\d{3}|\d*\.\d+"
)


@dataclass(frozen=True, slots=True)
class WrittenNumber:
    """The parts of a text such as "$5 million"."""

    number: Decimal
    # A currency such as "USD", or "percent".
    unit: str | None = None
    # 6 in "$5 million".
    zeros: int = 0

    def counted_in(self, unit: str | None) -> Decimal:
        """Return the number for a column with this unit.

        "5 million" is 5000000, but in a column of "USD million" it's 5.
        """

        if not self.zeros:
            return self.number
        return self.number.scaleb(self.zeros - _zeros_in(unit))


def parse_written_number(value: object) -> WrittenNumber | None:
    """Take a number apart, also one that is no text.

    None means that it isn't a number, or that something would get lost, as with 02104.
    """

    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        number = Decimal(str(value))
        return WrittenNumber(number) if number.is_finite() else None
    if not isinstance(value, str) or is_code(value):
        return None

    text, unit, zeros = _without_unit(value)
    below_zero = text.startswith("(") and text.endswith(")")
    if below_zero:
        text = text[1:-1].strip()
    match = _NUMBER.fullmatch(text)
    if match is None:
        return None
    if match["commas"]:
        text = text.replace(",", "")
    elif match["dots"]:
        text = text.replace(".", "")
    number = Decimal(text.replace(" ", "").replace(",", "."))
    return WrittenNumber(-abs(number) if below_zero else number, unit, zeros)


def read_number(value: object, *, unit: str | None = None) -> Decimal | None:
    """Read a number, also from text such as "$1,234.50", "(500)", "5 million" or "12%".

    `unit` is the unit of its column.
    """

    written = parse_written_number(value)
    return None if written is None else written.counted_in(unit)


def unit_next_to_number(text: str) -> str | None:
    """Return the currency in a text, such as "USD" for "$ 5", or "percent"."""

    return _without_unit(text)[1]


def is_code(value: object) -> bool:
    """Tell if digits are a name and not an amount, such as a zip code or a phone."""

    if not isinstance(value, str):
        return False
    return _CODE.fullmatch("".join(value.split())) is not None


def is_unclear(text: str) -> bool:
    """Tell if a number such as 1.200 can be read in two ways."""

    return _UNCLEAR.fullmatch(_digits(text)) is not None


class DecimalMarks:
    """Tells what marks the decimals in a table, such as the comma in 1.300,50."""

    def __init__(self, columns: Mapping[int, Mapping[Hashable, str]]) -> None:
        self._columns = columns

    def of(self, column: int) -> DecimalMark | None:
        """Return None if no number shows it, or if two of them disagree."""

        return _decimal_mark(self._columns[column].values()) or self._of_all_columns

    @cached_property
    def _of_all_columns(self) -> DecimalMark | None:
        # One person or program writes all the numbers of a table in the same way. But
        # in another column, 402.861.200 can be an article number.
        return _decimal_mark(
            text
            for texts in self._columns.values()
            for text in texts.values()
            if text.count(".") < 2
        )


def with_decimal_point(text: str) -> str:
    """Write a number with a decimal comma, such as 1.300,50, as 1300.50."""

    return text.replace(".", "").replace(",", ".")


def two_readings(text: str, *, comma: bool) -> tuple[str, str]:
    """Return how an unclear number such as 1.200 was read, and what else it can mean.

    With a decimal comma it's 1200, and otherwise 1.2.
    """

    with_comma, with_point = (
        f"{(read_number(reading) or Decimal(0)).normalize():f}"
        for reading in (with_decimal_point(text), text)
    )
    return (with_comma, with_point) if comma else (with_point, with_comma)


def _without_unit(text: str) -> tuple[str, str | None, int]:
    """Split "$5 million" into the number, its unit and its zeros."""

    text = text.replace("−", "-")
    found = list(_NEXT_TO_NUMBER.finditer(text))
    currency = next((match["currency"] for match in found if match["currency"]), None)
    unit = _CURRENCIES[currency.casefold()] if currency else None
    zeros = 0
    for match in found:
        if match["percent"]:
            unit = "percent"
        elif word := match["word"] or match["short"]:
            zeros += _ZEROS[word.casefold()]
        elif letter := match["letter"]:
            if currency is None:
                # 18K is gold and 4K is a screen, so without a currency it's just text.
                return text, None, 0
            zeros += _ZEROS_IN_A_LETTER[letter.casefold()]
    rest = _NEXT_TO_NUMBER.sub("", text) if found else text
    return " ".join(rest.split()), unit, zeros


def _decimal_mark(texts: Iterable[str]) -> DecimalMark | None:
    found: DecimalMark | None = None
    for text in texts:
        digits = _digits(text)
        if not digits or _UNCLEAR.fullmatch(digits) or _is_ip_address(digits):
            continue
        mark: DecimalMark
        if _DECIMAL_COMMA.fullmatch(digits):
            mark = ","
        elif _DECIMAL_POINT.fullmatch(digits):
            mark = "."
        else:
            continue
        if found not in (None, mark):
            return None
        found = mark
    return found


def _digits(text: str) -> str:
    """Return a number without its sign and its unit, and 1 200,5 as 1200,5."""

    if len(text) > _LONGEST_NUMBER or ("." not in text and "," not in text):
        # These can't show anything, and a sheet can have a lot of them.
        return ""
    if _JUST_DIGITS.fullmatch(text):
        return text
    return _GROUP_SPACE.sub("", _without_unit(text)[0]).strip("()+- ")


def _is_ip_address(digits: str) -> bool:
    if digits.count(".") != 3:
        return False
    return all(part.isdigit() and int(part) < 256 for part in digits.split("."))


def _zeros_in(unit: str | None) -> int:
    """Return 6 for "million" and "USD million"."""

    return _ZEROS.get(unit.split()[-1].casefold(), 0) if unit else 0


__all__ = [
    "CURRENCIES",
    "DecimalMark",
    "DecimalMarks",
    "WrittenNumber",
    "is_code",
    "is_unclear",
    "parse_written_number",
    "read_number",
    "two_readings",
    "unit_next_to_number",
    "with_decimal_point",
]
