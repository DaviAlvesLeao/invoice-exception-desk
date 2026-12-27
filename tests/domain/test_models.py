from decimal import Decimal

import pytest
from pydantic import ValidationError

from invoice_desk.domain.findings import Action, Cause, DiscrepancyType
from invoice_desk.domain.models import POLine, ReceiptLine


def test_money_rejects_float():
    with pytest.raises(ValidationError):
        POLine(sku="V-20", description="Valve", quantity=1, unit_price=23.5)


def test_money_rejects_more_than_two_decimal_places():
    with pytest.raises(ValidationError):
        POLine(sku="V-20", description="Valve", quantity=1, unit_price=Decimal("1.005"))


def test_money_always_has_two_decimal_places():
    line = POLine(sku="V-20", description="Valve", quantity=1, unit_price=Decimal("23.5"))
    assert str(line.unit_price) == "23.50"


def test_money_round_trips_as_string():
    line = POLine(sku="V-20", description="Valve", quantity=1, unit_price=Decimal("23.50"))
    assert '"23.50"' in line.model_dump_json()
    assert POLine.model_validate_json(line.model_dump_json()) == line


def test_quantity_must_be_positive():
    with pytest.raises(ValidationError):
        POLine(sku="V-20", description="Valve", quantity=0, unit_price=Decimal("1.00"))


def test_receipt_quantities_may_be_zero_but_not_negative():
    assert ReceiptLine(sku="V-20", accepted_quantity=0).damaged_quantity == 0
    with pytest.raises(ValidationError):
        ReceiptLine(sku="V-20", accepted_quantity=-1)


def test_models_reject_unknown_fields_and_mutation():
    with pytest.raises(ValidationError):
        ReceiptLine(sku="V-20", accepted_quantity=1, colour="red")
    with pytest.raises(ValidationError):
        ReceiptLine(sku="V-20", accepted_quantity=1).accepted_quantity = 2


def test_enum_values():
    assert len(Cause) == 11 and len(Action) == 5 and len(DiscrepancyType) == 4
