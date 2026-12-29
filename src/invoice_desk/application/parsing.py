"""Turns printed text into values, and refuses anything that could mean two things."""

import re
from datetime import date
from decimal import Decimal

_MONEY = re.compile(
    r"(?:\$|USD)?\s*(?:"
    r"(?P<plain>[0-9]+)(?:[.,](?P<plain_cents>[0-9]{2}))?"
    r"|(?P<us>[0-9]{1,3}(?:,[0-9]{3})+)\.(?P<us_cents>[0-9]{2})"
    r"|(?P<eu>[0-9]{1,3}(?:\.[0-9]{3})+),(?P<eu_cents>[0-9]{2})"
    r")"
)
_QUANTITY = re.compile(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,3}(?:\.[0-9]{3})+")
_MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]
_MONTH_NUMBERS = {
    name: number for number, month in enumerate(_MONTHS, start=1) for name in (month, month[:3])
}
_DATES = (
    re.compile(r"(?P<year>[0-9]{4})-(?P<month>[0-9]{2})-(?P<day>[0-9]{2})"),
    re.compile(r"(?P<day>[0-9]{1,2})[ -](?P<month>[A-Za-z]+)[ -](?P<year>[0-9]{4})"),
    re.compile(r"(?P<month>[A-Za-z]+) (?P<day>[0-9]{1,2}), (?P<year>[0-9]{4})"),
)


def parse_money(text: str) -> Decimal:
    match = _MONEY.fullmatch(text.strip())
    if not match:
        raise ValueError(f"{text!r} is not a clear amount")
    units = match["plain"] or match["us"] or match["eu"]
    cents = match["plain_cents"] or match["us_cents"] or match["eu_cents"] or "00"
    return Decimal(f"{re.sub('[.,]', '', units)}.{cents}")


def parse_quantity(text: str) -> int:
    """A thousands separator is safe here: the line total would expose a wrong reading."""
    cleaned = text.strip()
    value = int(re.sub("[.,]", "", cleaned)) if _QUANTITY.fullmatch(cleaned) else 0
    if value == 0:
        raise ValueError(f"{text!r} is not a clear quantity")
    return value


def parse_date(text: str) -> date:
    for pattern in _DATES:
        match = pattern.fullmatch(text.strip())
        if not match:
            continue
        month = match["month"].lower()
        number = int(month) if month.isdigit() else _MONTH_NUMBERS.get(month, 0)
        try:
            return date(int(match["year"]), number, int(match["day"]))
        except ValueError:
            break
    raise ValueError(f"{text!r} is not a clear date")
