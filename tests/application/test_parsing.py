from datetime import date
from decimal import Decimal

import pytest

from invoice_desk.application.parsing import parse_date, parse_money, parse_quantity


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("$1,359.08", "1359.08"),
        ("USD 1,359.08", "1359.08"),
        ("13.902,42", "13902.42"),
        ("87,99", "87.99"),
        ("0.50", "0.50"),
        ("1,234,567.89", "1234567.89"),
        (" 157.49 ", "157.49"),
        ("1500", "1500.00"),
    ],
)
def test_money_as_suppliers_print_it(text, value):
    assert parse_money(text) == Decimal(value)


@pytest.mark.parametrize(
    "text",
    [
        "1.234",
        "1,234",
        "",
        "-5.00",
        "12.345.67",
        "1,23.45",
        "EUR 5.00",
        "5.0",
        "NaN",
        "\u0663.\u0665\u0660",
    ],
)
def test_doubtful_money_is_refused(text):
    with pytest.raises(ValueError, match="amount"):
        parse_money(text)


@pytest.mark.parametrize(
    "text",
    ["2026-03-16", "16-Mar-2026", "16 March 2026", "March 16, 2026", "16 march 2026"],
)
def test_dates_as_suppliers_print_them(text):
    assert parse_date(text) == date(2026, 3, 16)


@pytest.mark.parametrize("text", ["03/04/2026", "2026-02-30", "16 Marchember 2026", "", "today"])
def test_doubtful_dates_are_refused(text):
    with pytest.raises(ValueError, match="date"):
        parse_date(text)


@pytest.mark.parametrize(("text", "value"), [("158", 158), ("1,200", 1200), ("1.200", 1200)])
def test_quantities(text, value):
    assert parse_quantity(text) == value


@pytest.mark.parametrize("text", ["", "1.5", "-3", "12 boxes", "0"])
def test_doubtful_quantities_are_refused(text):
    with pytest.raises(ValueError, match="quantity"):
        parse_quantity(text)
