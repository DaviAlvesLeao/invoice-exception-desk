import threading
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from invoice_desk.adapters.postgres.invoices import (
    add_invoice,
    change_state,
    get_invoice,
    lock_supplier,
    matched_invoices,
    read_pdf,
    replace_discrepancies,
    save_extraction,
)
from invoice_desk.adapters.postgres.migrate import apply_schema
from invoice_desk.domain.findings import DiscrepancyType
from invoice_desk.domain.matching import Discrepancy
from invoice_desk.domain.models import Invoice, InvoiceLine
from invoice_desk.domain.states import InvalidTransition, InvoiceState, ReviewReason

PDF = b"%PDF-1.7 fake"


def make_invoice(number="INV-1"):
    line = InvoiceLine(
        sku="V-20",
        description="Valve",
        quantity=2,
        unit_price=Decimal("10.50"),
        line_total=Decimal("21.00"),
    )
    return Invoice(
        supplier_name="Acme Valves",
        invoice_number=number,
        invoice_date=date(2026, 6, 1),
        po_number="PO-1",
        lines=(line,),
        total=Decimal("21.00"),
    )


def add_matched(conn, number, supplier_id="SUP-01"):
    invoice_id, _ = add_invoice(conn, number.encode())
    save_extraction(conn, invoice_id, make_invoice(number))
    replace_discrepancies(conn, invoice_id, supplier_id, ())
    return invoice_id


def events(conn):
    return conn.execute("SELECT event_type, payload FROM outbox ORDER BY id").fetchall()


def test_the_schema_can_be_applied_again_without_losing_data(conn):
    invoice_id, _ = add_invoice(conn, PDF)
    apply_schema(conn)
    assert get_invoice(conn, invoice_id).state is InvoiceState.RECEIVED


def test_the_same_file_is_stored_once(conn):
    invoice_id, created = add_invoice(conn, PDF)
    assert created
    assert add_invoice(conn, PDF) == (invoice_id, False)
    assert read_pdf(conn, invoice_id) == PDF


def test_an_unknown_invoice_is_an_error(conn):
    with pytest.raises(LookupError):
        get_invoice(conn, uuid4())
    with pytest.raises(LookupError):
        change_state(conn, uuid4(), InvoiceState.EXTRACTING)


def test_a_state_change_records_an_event(conn):
    invoice_id, _ = add_invoice(conn, PDF)
    change_state(conn, invoice_id, InvoiceState.EXTRACTING)
    change_state(
        conn,
        invoice_id,
        InvoiceState.NEEDS_REVIEW,
        ReviewReason.INVALID_EXTRACTION,
        ["total: is empty"],
    )
    stored = get_invoice(conn, invoice_id)
    assert stored.state is InvoiceState.NEEDS_REVIEW
    assert stored.review_reason is ReviewReason.INVALID_EXTRACTION
    assert stored.errors == ("total: is empty",)
    assert events(conn) == [
        ("invoice.extracting", {"from": "received", "reason": None}),
        ("invoice.needs_review", {"from": "extracting", "reason": "invalid_extraction"}),
    ]


def test_leaving_review_clears_the_old_reason(conn):
    invoice_id, _ = add_invoice(conn, PDF)
    change_state(conn, invoice_id, InvoiceState.EXTRACTING)
    change_state(conn, invoice_id, InvoiceState.NEEDS_REVIEW, ReviewReason.PO_NOT_FOUND, ["x"])
    change_state(conn, invoice_id, InvoiceState.MATCHING)
    stored = get_invoice(conn, invoice_id)
    assert (stored.review_reason, stored.errors) == (None, ())


def test_an_invalid_change_leaves_everything_as_it_was(conn):
    invoice_id, _ = add_invoice(conn, PDF)
    with pytest.raises(InvalidTransition):
        change_state(conn, invoice_id, InvoiceState.REVIEWED)
    assert get_invoice(conn, invoice_id).state is InvoiceState.RECEIVED
    assert events(conn) == []


def test_state_and_event_are_undone_together(conn):
    invoice_id, _ = add_invoice(conn, PDF)
    conn.commit()
    change_state(conn, invoice_id, InvoiceState.EXTRACTING)
    conn.rollback()
    assert get_invoice(conn, invoice_id).state is InvoiceState.RECEIVED
    assert events(conn) == []


def test_the_extracted_invoice_comes_back_unchanged(conn):
    invoice_id, _ = add_invoice(conn, PDF)
    save_extraction(conn, invoice_id, make_invoice())
    assert get_invoice(conn, invoice_id).invoice == make_invoice()


def test_discrepancies_keep_their_order_and_replace_the_old_ones(conn):
    invoice_id, _ = add_invoice(conn, PDF)
    price = Discrepancy(type=DiscrepancyType.PRICE, sku="V-9", amount_at_risk=Decimal("3.10"))
    quantity = Discrepancy(type=DiscrepancyType.QUANTITY, sku="V-2", amount_at_risk=Decimal("0"))
    duplicate = Discrepancy(
        type=DiscrepancyType.DUPLICATE, sku=None, amount_at_risk=Decimal("9"), duplicate_of="INV-7"
    )
    replace_discrepancies(conn, invoice_id, "SUP-01", [price, quantity])
    stored = get_invoice(conn, invoice_id)
    assert stored.supplier_id == "SUP-01"
    assert stored.discrepancies == (price, quantity)
    assert str(stored.discrepancies[0].amount_at_risk) == "3.10"
    replace_discrepancies(conn, invoice_id, "SUP-01", [duplicate])
    assert get_invoice(conn, invoice_id).discrepancies == (duplicate,)


def test_only_earlier_comparisons_of_the_supplier_are_visible(conn):
    first = add_matched(conn, "INV-1")
    add_matched(conn, "INV-2", supplier_id="SUP-02")
    second = add_matched(conn, "INV-3")
    waiting, _ = add_invoice(conn, b"not compared yet")

    def numbers(before):
        return [invoice.invoice_number for invoice in matched_invoices(conn, "SUP-01", before)]

    assert numbers(waiting) == ["INV-1", "INV-3"]
    assert numbers(second) == ["INV-1"]
    assert numbers(first) == []
    # Comparing the first one again must not make it look newer than the second.
    replace_discrepancies(conn, first, "SUP-01", ())
    assert numbers(first) == []
    assert numbers(second) == ["INV-1"]


def test_one_supplier_is_compared_by_one_worker_at_a_time(connect):
    first, second = connect(), connect()
    lock_supplier(first, "SUP-01")
    lock_supplier(second, "SUP-02")
    entered = threading.Event()

    def wait_for_lock():
        lock_supplier(second, "SUP-01")
        entered.set()

    thread = threading.Thread(target=wait_for_lock)
    thread.start()
    assert not entered.wait(0.3)
    first.commit()
    assert entered.wait(5)
    thread.join()


def test_who_waited_for_the_lock_is_later_even_if_it_started_first(connect):
    early, late = connect(), connect()
    waiting, _ = add_invoice(early, b"started first")
    add_matched(late, "INV-1")
    late.commit()
    save_extraction(early, waiting, make_invoice("INV-2"))
    replace_discrepancies(early, waiting, "SUP-01", ())
    assert [i.invoice_number for i in matched_invoices(early, "SUP-01", waiting)] == ["INV-1"]
