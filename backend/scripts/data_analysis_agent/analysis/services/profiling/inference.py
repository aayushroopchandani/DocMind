from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from ...models import ProfiledDataType


_MISSING_TEXT = {
    "",
    "-",
    "--",
    "—",
    "–",
    "n/a",
    "na",
    "n.m.",
    "nm",
    "nil",
    "none",
    "null",
    "not available",
}
_BOOLEAN_TRUE = {"true", "yes", "y"}
_BOOLEAN_FALSE = {"false", "no", "n"}
# The time of day after a date. It is recognized, but only the day counts.
TIME_OF_DAY = (
    r"(?:(?:,?\s+|t)\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:\s*[ap]\.?m\.?)?"
    r"(?:\s*(?:z|utc|gmt|[+-]\d{2}:?\d{2}))?)?"
)
_YEAR_FIRST_DATE_RE = re.compile(
    r"^(?P<year>(?:19|20)\d{2})(?P<separator>[-/.])(?P<month>\d{1,2})(?P=separator)"
    rf"(?P<day>\d{{1,2}}){TIME_OF_DAY}$",
    re.IGNORECASE,
)
_CALENDAR_YEAR_RE = re.compile(r"^(?P<year>(?:19|20)\d{2})$")
_FISCAL_YEAR_RE = re.compile(
    r"^(?:fy|fiscal\s*year)\s*['’]?(?P<year>(?:19|20)?\d{2})$",
    re.IGNORECASE,
)
_YEAR_RANGE_RE = re.compile(
    r"^(?P<start>(?:19|20)\d{2})\s*[-–/]\s*(?P<end>\d{2}|(?:19|20)\d{2})$"
)
_VERBOSE_YEAR_CONTEXT_RE = re.compile(
    r"\b(?:year\s+ended|fiscal\s+year|as\s+of|period|"
    r"january|february|march|april|may|june|july|august|"
    r"september|october|november|december)\b",
    re.IGNORECASE,
)
_YEAR_TOKEN_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_YEAR_PREFIX_RE = re.compile(r"^(?P<year>(?:19|20)\d{2})\s*(?:[/|:-]|$)")
_QUARTER_RE = re.compile(
    r"^(?:q(?P<q1>[1-4])\s*[-/]?\s*(?P<y1>(?:19|20)\d{2})|"
    r"(?P<y2>(?:19|20)\d{2})\s*[-/]?\s*q(?P<q2>[1-4]))$",
    re.IGNORECASE,
)
MONTH_NAME = (
    r"(?P<month>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
    r"jun(?:e)?|jul(?:y)?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?)"
)
_MONTH_RE = re.compile(
    rf"^{MONTH_NAME}(?:\s+|[-/])?(?P<year>(?:19|20)\d{{2}})?$",
    re.IGNORECASE,
)
# In this order: 1,234.5 or 12,34,567.5, then 1.234,5, then 1 234.5, then 1234.5 or 0,5.
_NUMBER_RE = re.compile(
    r"[+-]?\s?(?:"
    r"(?P<commas>[1-9]\d{0,2}(?:,\s?\d{2,3})*,\s?\d{3}(?:\.\d*)?)|"
    r"(?P<dots>[1-9]\d{0,2}(?:(?:\.\d{3}){2,}|(?:\.\d{3})+,\d*))|"
    r"[1-9]\d{0,2}(?:\s\d{3})+(?:[.,]\d*)?|"
    r"\d+(?:[.,]\d*)?|"
    r"[.,]\d+"
    r")"
)
_CURRENCY_OR_SCALE_RE = re.compile(
    r"(?:us\$|[₹$€£%]|\b(?:usd|inr|eur|gbp|crores?|lakhs?|millions?|"
    r"billions?|thousands?|mn|bn|k)\b)",
    re.IGNORECASE,
)
# As a number, 02104 loses its zero, a phone number its plus sign, and a long ID its
# last digits.
_CODE_RE = re.compile(r"[+-]?0\d+|[+-]?\d{16,}|\+\d{8,}")
# What a formula shows when it goes wrong, such as #DIV/0!.
_ERROR_RE = re.compile(r"#(?:N/A|[A-Z0/]+[!?])")
# From here on, a sheet and the engine can't tell every whole number from the next one.
_LARGEST_WHOLE_NUMBER = 2**53
_TIME_LABEL_RE = re.compile(
    r"\b(?:date|year|fiscal|period|quarter|month|fy)\b", re.IGNORECASE
)
_UNIT_CURRENCY_PATTERNS = (
    (re.compile(r"₹|\binr\b", re.IGNORECASE), "INR"),
    (re.compile(r"\$|\busd\b", re.IGNORECASE), "USD"),
    (re.compile(r"€|\beur\b", re.IGNORECASE), "EUR"),
    (re.compile(r"£|\bgbp\b", re.IGNORECASE), "GBP"),
)
_UNIT_SCALE_PATTERNS = (
    (re.compile(r"\b(?:billion|billions|bn)\b", re.IGNORECASE), "billion"),
    (re.compile(r"\b(?:million|millions|mn)\b", re.IGNORECASE), "million"),
    (re.compile(r"\b(?:thousand|thousands|k)\b", re.IGNORECASE), "thousand"),
    (re.compile(r"\b(?:crore|crores)\b", re.IGNORECASE), "crore"),
    (re.compile(r"\b(?:lakh|lakhs)\b", re.IGNORECASE), "lakh"),
)
MONTH_NUMBERS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


@dataclass(frozen=True, slots=True)
class PeriodValue:
    format: str
    label: str
    sort_key: tuple[int, int, int]
    interval_index: int | None = None


@dataclass(frozen=True, slots=True)
class ValueObservation:
    kind: ProfiledDataType
    display: str
    canonical: str
    # Also for a year such as 2024, because that can be an amount as well.
    numeric: float | None = None
    period: PeriodValue | None = None


def normalize_text(value: Any) -> str:
    normalized = "" if value is None else str(value)
    return " ".join(normalized.split()).strip()


def is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return isinstance(value, str) and normalize_text(value).casefold() in _MISSING_TEXT


def is_error(value: Any) -> bool:
    """Tell if a cell only shows that its formula went wrong, such as #DIV/0!."""

    return isinstance(value, str) and _ERROR_RE.fullmatch(value.strip()) is not None


def is_code(value: Any) -> bool:
    """Tell if digits are a name and not an amount, such as a zip code or a phone number."""

    return (
        isinstance(value, str)
        and _CODE_RE.fullmatch("".join(value.split())) is not None
    )


def canonical_value(value: Any) -> str:
    if isinstance(value, str):
        return normalize_text(value).casefold()
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
    return str(value)


def _four_digit_year(value: str) -> int:
    year = int(value)
    return 2000 + year if year < 100 else year


def calendar_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_year_first_date(text: str) -> date | None:
    """Read a date that can't be misunderstood, such as 2025-01-05 or 2025/1/5 10:30."""

    match = _YEAR_FIRST_DATE_RE.fullmatch(text)
    if match is None:
        return None
    return calendar_date(
        int(match.group("year")),
        int(match.group("month")),
        int(match.group("day")),
    )


def _date_period(value: date) -> PeriodValue:
    return PeriodValue(
        "date",
        value.isoformat(),
        (value.year, value.month, value.day),
    )


def parse_period(value: Any, *, label: str = "") -> PeriodValue | None:
    if isinstance(value, datetime):
        return _date_period(value.date())
    if isinstance(value, date):
        return _date_period(value)

    text = normalize_text(value)
    if not text:
        return None
    # Before looking for a year, because 2025-01-05 is more than the year 2025.
    full_date = parse_year_first_date(text)
    if full_date is not None:
        return _date_period(full_date)
    match = _FISCAL_YEAR_RE.fullmatch(text)
    if match:
        year = _four_digit_year(match.group("year"))
        return PeriodValue("fiscal_year", f"FY{year}", (year, 0, 0), year)
    match = _YEAR_RANGE_RE.fullmatch(text)
    if match:
        start = int(match.group("start"))
        end = _four_digit_year(match.group("end"))
        if end < start:
            end += 100
        return PeriodValue(
            "year_range",
            f"{start}-{str(end)[-2:]}",
            (start, end, 0),
            start,
        )
    match = _QUARTER_RE.fullmatch(text)
    if match:
        quarter = int(match.group("q1") or match.group("q2"))
        year = int(match.group("y1") or match.group("y2"))
        return PeriodValue(
            "quarter",
            f"{year} Q{quarter}",
            (year, quarter, 0),
            (year * 4) + quarter - 1,
        )
    match = _MONTH_RE.fullmatch(text)
    if match:
        month = MONTH_NUMBERS[match.group("month")[:3].casefold()]
        year_text = match.group("year")
        year = int(year_text) if year_text else 0
        return PeriodValue(
            "month",
            f"{year:04d}-{month:02d}" if year else f"month-{month:02d}",
            (year, month, 0),
            ((year * 12) + month - 1) if year else None,
        )
    match = _CALENDAR_YEAR_RE.fullmatch(text)
    if match and (
        _TIME_LABEL_RE.search(label)
        or normalize_text(label).casefold() == text.casefold()
        or not normalize_text(label)
    ):
        year = int(match.group("year"))
        return PeriodValue("calendar_year", str(year), (year, 0, 0), year)

    # Annual-report headers often wrap one period in descriptive text, for
    # example "Year Ended December 31, 2024 / Revenue". Only accept a single
    # unambiguous year so comparison labels containing two periods are not
    # silently collapsed.
    year_tokens = _YEAR_TOKEN_RE.findall(text)
    prefix_match = _YEAR_PREFIX_RE.match(text)
    if len(year_tokens) == 1 and (
        _VERBOSE_YEAR_CONTEXT_RE.search(text) or prefix_match is not None
    ):
        year = int(year_tokens[0])
        if re.search(r"\bfiscal\s+year\b|\bfy\b", text, re.IGNORECASE):
            return PeriodValue(
                "fiscal_year",
                f"FY{year}",
                (year, 0, 0),
                year,
            )
        return PeriodValue("calendar_year", str(year), (year, 0, 0), year)

    try:
        return _date_period(date.fromisoformat(text))
    except ValueError:
        pass
    readings = set()
    for pattern in ("%d-%m-%Y", "%m-%d-%Y", "%d-%b-%Y", "%b-%d-%Y"):
        try:
            readings.add(datetime.strptime(text, pattern).date())
        except ValueError:
            continue
    # 05-01-2025 can be in January or in May. One value alone can't tell, and a guess
    # for each value would put a column's dates in different months.
    return _date_period(readings.pop()) if len(readings) == 1 else None


def read_number(value: Any) -> Decimal | None:
    """Read a number, also from text such as "$1,234.50", "(500)" or "12%".

    None means that it isn't one, or that something would get lost, as with 02104.
    """

    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        number = Decimal(str(value))
        return number if number.is_finite() else None
    if not isinstance(value, str) or is_code(value):
        return None

    text = normalize_text(_CURRENCY_OR_SCALE_RE.sub("", value.replace("−", "-")))
    below_zero = text.startswith("(") and text.endswith(")")
    if below_zero:
        text = text[1:-1].strip()
    match = _NUMBER_RE.fullmatch(text)
    if match is None:
        return None
    if match["commas"]:
        text = text.replace(",", "")
    elif match["dots"]:
        text = text.replace(".", "")
    number = Decimal(text.replace(" ", "").replace(",", "."))
    return -abs(number) if below_zero else number


def parse_number(value: Any) -> tuple[float, bool] | None:
    """Return a value as a number, and whether it's a whole one."""

    number = read_number(value)
    if number is None:
        return None
    numeric = float(number)
    return numeric, numeric.is_integer() and abs(numeric) < _LARGEST_WHOLE_NUMBER


def observe_value(value: Any, *, label: str) -> ValueObservation | None:
    if is_missing(value):
        return None
    display = normalize_text(value) if isinstance(value, str) else str(value)
    canonical = canonical_value(value)

    if isinstance(value, bool):
        return ValueObservation(ProfiledDataType.BOOLEAN, display, canonical)
    if isinstance(value, str):
        lowered = display.casefold()
        if lowered in _BOOLEAN_TRUE | _BOOLEAN_FALSE:
            return ValueObservation(ProfiledDataType.BOOLEAN, display, canonical)

    period = parse_period(value, label=label)
    numeric, is_integer = parse_number(value) or (None, False)
    if period is not None:
        kind = {
            "calendar_year": ProfiledDataType.CALENDAR_YEAR,
            "fiscal_year": ProfiledDataType.FISCAL_PERIOD,
            "year_range": ProfiledDataType.FISCAL_PERIOD,
            "quarter": ProfiledDataType.QUARTER,
            "month": ProfiledDataType.MONTH,
            "date": ProfiledDataType.DATE,
        }[period.format]
    elif numeric is not None:
        kind = ProfiledDataType.INTEGER if is_integer else ProfiledDataType.NUMBER
    else:
        kind = ProfiledDataType.STRING
    return ValueObservation(kind, display, canonical, numeric=numeric, period=period)


def detect_unit(*values: Any) -> str | None:
    text = " ".join(normalize_text(value) for value in values if value is not None)
    if not text:
        return None
    if "%" in text or re.search(r"\bpercent(?:age)?\b", text, re.IGNORECASE):
        return "percent"
    currency = next(
        (name for pattern, name in _UNIT_CURRENCY_PATTERNS if pattern.search(text)),
        None,
    )
    scale = next(
        (name for pattern, name in _UNIT_SCALE_PATTERNS if pattern.search(text)),
        None,
    )
    return " ".join(part for part in (currency, scale) if part) or None
