"""The matching rules, one block at a time.

Run one block with, for example: pytest tests/domain/test_matching.py -k TestPrice -q
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from invoice_desk.domain.findings import DiscrepancyType
from invoice_desk.domain.matching import (
    Discrepancy,
    History,
    MatchingLimits,
    match_invoice,
    normalize_invoice_number,
)
from invoice_desk.domain.models import (
    Invoice,
    InvoiceLine,
    POLine,
    PostedInvoice,
    PurchaseOrder,
    Receipt,
    ReceiptLine,
)

TODAY = date(2026, 6, 1)


def make_invoice(*items, number="INV-000500", on=TODAY, po="PO-1"):
    """Each item is (sku, quantity, unit price)."""
    lines = tuple(
        InvoiceLine(
            sku=sku,
            description=sku,
            quantity=quantity,
            unit_price=Decimal(price),
            line_total=quantity * Decimal(price),
        )
        for sku, quantity, price in items
    )
    return Invoice(
        supplier_name="Acme Valves",
        invoice_number=number,
        invoice_date=on,
        po_number=po,
        lines=lines,
        total=sum((line.line_total for line in lines), Decimal("0.00")),
    )


def make_order(*items):
    return PurchaseOrder(
        po_number="PO-1",
        supplier_id="SUP-01",
        issued_on=date(2026, 5, 1),
        lines=tuple(
            POLine(sku=sku, description=sku, quantity=quantity, unit_price=Decimal(price))
            for sku, quantity, price in items
        ),
    )


def make_receipt(*items, receipt_id="GR-1"):
    """Each item is (sku, accepted) or (sku, accepted, damaged)."""
    return Receipt(
        receipt_id=receipt_id,
        po_number="PO-1",
        received_on=date(2026, 5, 20),
        lines=tuple(
            ReceiptLine(
                sku=item[0],
                accepted_quantity=item[1],
                damaged_quantity=item[2] if len(item) > 2 else 0,
            )
            for item in items
        ),
    )


def posted(invoice, status="posted"):
    return PostedInvoice(supplier_id="SUP-01", invoice=invoice, status=status)


def found(type_, sku, amount, duplicate_of=None):
    return Discrepancy(
        type=type_, sku=sku, amount_at_risk=Decimal(amount), duplicate_of=duplicate_of
    )


PRICE = DiscrepancyType.PRICE
QUANTITY = DiscrepancyType.QUANTITY
DUPLICATE = DiscrepancyType.DUPLICATE
UNKNOWN_ITEM = DiscrepancyType.UNKNOWN_ITEM


class TestNormalizeNumber:
    @pytest.mark.parametrize(
        "written", ["INV-008528", "INV-8528", "inv 8528", "INV8528", "Inv. 8528", " inv-8528 "]
    )
    def test_different_ways_to_write_one_number_are_equal(self, written):
        assert normalize_invoice_number(written) == normalize_invoice_number("INV-008528")

    @pytest.mark.parametrize(
        ("one", "other"),
        [
            ("INV-1", "INV-2"),
            ("INV-1", "CR-1"),
            ("INV-10", "INV-1"),
            ("INV-1-23", "INV-12-3"),
        ],
    )
    def test_different_numbers_stay_different(self, one, other):
        assert normalize_invoice_number(one) != normalize_invoice_number(other)


class TestUnknownItem:
    def test_item_missing_from_the_order_is_only_an_unknown_item(self):
        result = match_invoice(
            make_invoice(("V-99", 3, "20.00")),
            make_order(("V-20", 10, "10.00")),
            [],
            History(),
        )
        assert result == (found(UNKNOWN_ITEM, "V-99", "60.00"),)

    def test_two_lines_of_one_unknown_item_give_one_discrepancy(self):
        result = match_invoice(
            make_invoice(("V-99", 3, "20.00"), ("V-99", 1, "5.00")),
            make_order(("V-20", 10, "10.00")),
            [],
            History(),
        )
        assert result == (found(UNKNOWN_ITEM, "V-99", "65.00"),)


class TestPrice:
    def compare(self, billed, ordered="100.00", **options):
        return match_invoice(
            make_invoice(("V-20", 10, billed)),
            make_order(("V-20", 10, ordered)),
            [make_receipt(("V-20", 10))],
            History(),
            **options,
        )

    def test_same_price_is_fine(self):
        assert self.compare("100.00") == ()

    def test_exactly_one_percent_is_still_fine(self):
        assert self.compare("101.00") == ()
        assert self.compare("99.00") == ()

    def test_one_cent_beyond_the_tolerance_is_a_discrepancy(self):
        assert self.compare("101.01") == (found(PRICE, "V-20", "10.10"),)

    def test_undercharge_is_reported_with_nothing_at_risk(self):
        assert self.compare("90.00") == (found(PRICE, "V-20", "0.00"),)

    def test_tolerance_is_configurable(self):
        assert self.compare("104.00", limits=MatchingLimits(price_tolerance=Decimal("0.05"))) == ()


class TestQuantity:
    ORDER = make_order(("V-20", 10, "5.00"))

    def compare(self, invoice, receipts, *earlier):
        return match_invoice(invoice, self.ORDER, receipts, History(posted=earlier))

    def test_nothing_received_means_everything_is_in_excess(self):
        result = self.compare(make_invoice(("V-20", 10, "5.00")), [])
        assert result == (found(QUANTITY, "V-20", "50.00"),)

    def test_only_the_excess_is_at_risk(self):
        result = self.compare(make_invoice(("V-20", 10, "5.00")), [make_receipt(("V-20", 7))])
        assert result == (found(QUANTITY, "V-20", "15.00"),)

    def test_billing_less_than_received_is_fine(self):
        assert self.compare(make_invoice(("V-20", 4, "5.00")), [make_receipt(("V-20", 10))]) == ()

    def test_deliveries_add_up(self):
        receipts = [make_receipt(("V-20", 6)), make_receipt(("V-20", 4), receipt_id="GR-2")]
        assert self.compare(make_invoice(("V-20", 10, "5.00")), receipts) == ()

    def test_damaged_units_are_not_received_units(self):
        result = self.compare(make_invoice(("V-20", 10, "5.00")), [make_receipt(("V-20", 8, 2))])
        assert result == (found(QUANTITY, "V-20", "10.00"),)

    def test_posted_invoices_use_up_the_received_quantity(self):
        earlier = posted(make_invoice(("V-20", 6, "5.00"), number="INV-1"))
        result = self.compare(
            make_invoice(("V-20", 5, "5.00")), [make_receipt(("V-20", 10))], earlier
        )
        assert result == (found(QUANTITY, "V-20", "5.00"),)

    def test_cancelled_invoices_use_nothing(self):
        earlier = posted(make_invoice(("V-20", 6, "5.00"), number="INV-1"), "cancelled")
        invoice = make_invoice(("V-20", 5, "5.00"))
        assert self.compare(invoice, [make_receipt(("V-20", 10))], earlier) == ()

    def test_invoices_of_another_order_use_nothing(self):
        earlier = posted(make_invoice(("V-20", 6, "5.00"), number="INV-1", po="PO-2"))
        invoice = make_invoice(("V-20", 5, "5.00"))
        assert self.compare(invoice, [make_receipt(("V-20", 10))], earlier) == ()

    def test_an_order_billed_beyond_its_receipts_leaves_nothing_available(self):
        earlier = posted(make_invoice(("V-20", 12, "5.00"), number="INV-1"))
        result = self.compare(
            make_invoice(("V-20", 1, "5.00")), [make_receipt(("V-20", 10))], earlier
        )
        assert result == (found(QUANTITY, "V-20", "5.00"),)

    def test_two_lines_of_one_item_are_added_before_comparing(self):
        invoice = make_invoice(("V-20", 6, "5.00"), ("V-20", 6, "5.00"))
        result = self.compare(invoice, [make_receipt(("V-20", 10))])
        assert result == (found(QUANTITY, "V-20", "10.00"),)


class TestDuplicate:
    ITEMS = (("V-20", 10, "5.00"), ("V-30", 2, "7.00"))

    def compare(self, invoice, history):
        return match_invoice(
            invoice,
            make_order(*self.ITEMS),
            [make_receipt(("V-20", 10), ("V-30", 2))],
            history,
        )

    def test_same_number_written_differently(self):
        earlier = posted(make_invoice(("V-20", 1, "5.00"), number="INV-000500"))
        result = self.compare(
            make_invoice(*self.ITEMS, number="inv 500"), History(posted=(earlier,))
        )
        assert result == (found(DUPLICATE, None, "64.00", "INV-000500"),)

    def test_same_content_under_another_number(self):
        earlier = posted(make_invoice(*self.ITEMS, number="INV-1", on=TODAY - timedelta(days=30)))
        result = self.compare(make_invoice(*self.ITEMS), History(posted=(earlier,)))
        assert result == (found(DUPLICATE, None, "64.00", "INV-1"),)

    def test_the_order_of_the_lines_does_not_matter(self):
        earlier = posted(make_invoice(*reversed(self.ITEMS), number="INV-1"))
        result = self.compare(make_invoice(*self.ITEMS), History(posted=(earlier,)))
        assert result == (found(DUPLICATE, None, "64.00", "INV-1"),)

    @pytest.mark.parametrize(("days", "is_duplicate"), [(90, True), (91, False)])
    def test_same_content_only_counts_for_ninety_days(self, days, is_duplicate):
        earlier = posted(make_invoice(*self.ITEMS, number="INV-1", on=TODAY - timedelta(days=days)))
        result = self.compare(make_invoice(*self.ITEMS), History(posted=(earlier,)))
        assert (DUPLICATE in [item.type for item in result]) is is_duplicate

    def test_same_content_for_another_order_is_fine(self):
        earlier = posted(make_invoice(*self.ITEMS, number="INV-1", po="PO-2"))
        assert self.compare(make_invoice(*self.ITEMS), History(posted=(earlier,))) == ()

    def test_a_cancelled_invoice_makes_no_duplicate(self):
        earlier = posted(make_invoice(*self.ITEMS, number="INV-000500"), "cancelled")
        assert self.compare(make_invoice(*self.ITEMS), History(posted=(earlier,))) == ()

    def test_an_invoice_still_in_progress_reveals_a_duplicate(self):
        earlier = make_invoice(*self.ITEMS, number="INV-1")
        result = self.compare(make_invoice(*self.ITEMS), History(in_progress=(earlier,)))
        assert result == (found(DUPLICATE, None, "64.00", "INV-1"),)

    def test_an_invoice_still_in_progress_uses_no_quantity(self):
        earlier = make_invoice(("V-20", 9, "5.00"), number="INV-1")
        assert self.compare(make_invoice(*self.ITEMS), History(in_progress=(earlier,))) == ()

    def test_a_duplicate_is_the_only_discrepancy(self):
        wrong = make_invoice(("V-20", 99, "50.00"), ("V-99", 1, "1.00"))
        result = self.compare(wrong, History(posted=(posted(wrong),)))
        assert [item.type for item in result] == [DUPLICATE]


class TestCombined:
    def test_a_correct_invoice_has_no_discrepancies(self):
        items = (("V-20", 10, "5.00"), ("V-30", 2, "7.00"))
        receipt = make_receipt(("V-20", 10), ("V-30", 2))
        assert match_invoice(make_invoice(*items), make_order(*items), [receipt], History()) == ()

    def test_items_keep_the_invoice_order_with_price_before_quantity(self):
        result = match_invoice(
            make_invoice(("V-30", 4, "8.00"), ("V-99", 1, "3.00"), ("V-20", 10, "6.00")),
            make_order(("V-20", 10, "5.00"), ("V-30", 4, "7.00")),
            [make_receipt(("V-20", 9), ("V-30", 4))],
            History(),
        )
        assert result == (
            found(PRICE, "V-30", "4.00"),
            found(UNKNOWN_ITEM, "V-99", "3.00"),
            found(PRICE, "V-20", "10.00"),
            found(QUANTITY, "V-20", "6.00"),
        )
