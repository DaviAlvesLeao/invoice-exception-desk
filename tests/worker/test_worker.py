import json
import threading
from datetime import date, timedelta
from decimal import Decimal

import pytest
from psycopg.pq import TransactionStatus

from datagen.pdf import layout_for, render_invoice
from invoice_desk.adapters.postgres.invoices import get_invoice
from invoice_desk.application.ports import TemporaryFailure
from invoice_desk.domain.findings import DiscrepancyType
from invoice_desk.domain.models import (
    Invoice,
    InvoiceLine,
    POLine,
    PurchaseOrder,
    Receipt,
    ReceiptLine,
    Supplier,
)
from invoice_desk.domain.states import InvoiceState, ReviewReason
from invoice_desk.worker import ExtractStep, MatchStep, run_once, submit

LEASE = timedelta(minutes=5)


def make_invoice(number="INV-1", price="10.00", po="PO-1", supplier="Acme Valves"):
    line = InvoiceLine(
        sku="AV-1000",
        description="Ball valve",
        quantity=5,
        unit_price=Decimal(price),
        line_total=5 * Decimal(price),
    )
    return Invoice(
        supplier_name=supplier,
        invoice_number=number,
        invoice_date=date(2026, 6, 1),
        po_number=po,
        lines=(line,),
        total=line.line_total,
    )


def as_pdf(invoice, layout="SUP-01"):
    return render_invoice(invoice, layout_for(layout))


class FakeErp:
    def __init__(self):
        self.down = False
        self.before_answer = lambda: None

    def find_supplier(self, name):
        if self.down:
            raise TemporaryFailure("the ERP is down")
        return Supplier(supplier_id="SUP-01", name=name) if name == "Acme Valves" else None

    def purchase_order(self, po_number):
        owner = {"PO-1": "SUP-01", "PO-OTHER": "SUP-02"}.get(po_number)
        if owner is None:
            return None
        line = POLine(
            sku="AV-1000", description="Ball valve", quantity=5, unit_price=Decimal("10.00")
        )
        return PurchaseOrder(
            po_number=po_number, supplier_id=owner, issued_on=date(2026, 5, 1), lines=(line,)
        )

    def receipts(self, po_number):
        line = ReceiptLine(sku="AV-1000", accepted_quantity=5)
        return (
            Receipt(
                receipt_id="GR-1",
                po_number=po_number,
                received_on=date(2026, 5, 20),
                lines=(line,),
            ),
        )

    def posted_invoices(self, supplier_id):
        self.before_answer()
        return ()


class FakeModel:
    """Reads the invoice perfectly, by looking up the number printed on it."""

    def __init__(self, *invoices):
        self.invoices = invoices

    def complete(self, system, user, schema):
        invoice = next(i for i in self.invoices if i.invoice_number in user)
        answer = invoice.model_dump(mode="json", exclude={"note"})
        for line in answer["lines"]:
            line["quantity"] = str(line["quantity"])
        answer["invoice_date"] = invoice.invoice_date.strftime("%d %B %Y")
        return json.dumps(answer)


class Desk:
    def __init__(self, conn, *invoices):
        self.conn = conn
        self.erp = FakeErp()
        self.steps = {
            "extract": ExtractStep(FakeModel(*invoices)),
            "match": MatchStep(self.erp),
        }

    def submit(self, pdf):
        with self.conn.transaction():
            invoice_id, _ = submit(self.conn, pdf)
        return invoice_id

    def run(self, conn=None):
        return run_once(conn or self.conn, self.steps, LEASE)

    def run_all(self):
        while self.run():
            pass

    def get(self, invoice_id):
        with self.conn.transaction():
            return get_invoice(self.conn, invoice_id)

    def all(self, query):
        with self.conn.transaction():
            return self.conn.execute(query).fetchall()

    def make_due(self):
        """Pretend that waits are over and that crashed workers are long gone."""
        with self.conn.transaction():
            self.conn.execute(
                "UPDATE jobs SET run_at = now() - interval '1 second', "
                "locked_until = now() - interval '1 second'"
            )


def test_a_correct_invoice_waits_for_a_simple_confirmation(conn):
    desk = Desk(conn, make_invoice())
    invoice_id = desk.submit(as_pdf(make_invoice()))
    desk.run_all()
    stored = desk.get(invoice_id)
    assert stored.state is InvoiceState.NEEDS_REVIEW
    assert stored.review_reason is ReviewReason.NO_DISCREPANCIES
    assert stored.invoice == make_invoice()
    assert stored.discrepancies == ()


def test_a_wrong_price_goes_to_investigation(conn):
    invoice = make_invoice(price="12.00")
    desk = Desk(conn, invoice)
    invoice_id = desk.submit(as_pdf(invoice))
    desk.run_all()
    stored = desk.get(invoice_id)
    assert stored.state is InvoiceState.INVESTIGATING
    (found,) = stored.discrepancies
    assert (found.type, found.amount_at_risk) == (DiscrepancyType.PRICE, Decimal("10.00"))
    # Nobody handles this kind of job in this stage, so it waits.
    jobs = desk.all("SELECT kind, status FROM jobs ORDER BY id")
    assert jobs == [("extract", "done"), ("match", "done"), ("investigate", "pending")]


@pytest.mark.parametrize(
    ("invoice", "reason"),
    [
        (make_invoice(po="PO-404"), ReviewReason.PO_NOT_FOUND),
        (make_invoice(po="PO-OTHER"), ReviewReason.PO_SUPPLIER_MISMATCH),
        (make_invoice(supplier="Unknown Ltd"), ReviewReason.SUPPLIER_NOT_FOUND),
    ],
)
def test_what_cannot_be_compared_goes_to_a_person(conn, invoice, reason):
    desk = Desk(conn, invoice)
    invoice_id = desk.submit(as_pdf(invoice))
    desk.run_all()
    stored = desk.get(invoice_id)
    assert (stored.state, stored.review_reason) == (InvoiceState.NEEDS_REVIEW, reason)
    assert stored.errors
    assert stored.discrepancies == ()


@pytest.mark.parametrize("pdf", [b"not a pdf", as_pdf(make_invoice())])
def test_an_unreadable_invoice_goes_to_a_person(conn, pdf):
    # The model answers with another invoice, so its fields are not on the document.
    desk = Desk(conn, make_invoice())
    desk.steps["extract"] = ExtractStep(FakeModel(make_invoice(number="")))
    invoice_id = desk.submit(pdf)
    desk.run_all()
    stored = desk.get(invoice_id)
    assert stored.review_reason is ReviewReason.INVALID_EXTRACTION
    assert stored.errors


def test_the_same_file_is_processed_once(conn):
    desk = Desk(conn, make_invoice())
    pdf = as_pdf(make_invoice())
    assert desk.submit(pdf) == desk.submit(pdf)
    assert len(desk.all("SELECT 1 FROM jobs")) == 1


def test_an_outage_is_not_a_discrepancy(conn):
    desk = Desk(conn, make_invoice())
    invoice_id = desk.submit(as_pdf(make_invoice()))
    desk.run()
    desk.erp.down = True
    assert desk.run() is True
    assert desk.get(invoice_id).state is InvoiceState.MATCHING
    assert desk.all("SELECT status, last_error FROM jobs WHERE kind = 'match'") == [
        ("pending", "TemporaryFailure: the ERP is down")
    ]
    assert desk.run() is False  # it waits before trying again
    desk.erp.down = False
    desk.make_due()
    desk.run_all()
    assert desk.get(invoice_id).review_reason is ReviewReason.NO_DISCREPANCIES


def test_a_lasting_outage_ends_in_failed(conn):
    desk = Desk(conn, make_invoice())
    invoice_id = desk.submit(as_pdf(make_invoice()))
    desk.run()
    desk.erp.down = True
    for _ in range(5):
        desk.make_due()
        desk.run()
    assert desk.get(invoice_id).state is InvoiceState.FAILED
    desk.make_due()
    assert desk.run() is False


class Killed(BaseException):
    """Stands for a worker that disappears without cleaning up."""


def test_a_killed_worker_leaves_one_result_after_the_retry(conn):
    invoice = make_invoice(price="12.00")
    desk = Desk(conn, invoice)
    invoice_id = desk.submit(as_pdf(invoice))
    desk.run()

    def die():
        raise Killed

    desk.erp.before_answer = die
    with pytest.raises(Killed):
        desk.run()
    desk.erp.before_answer = lambda: None
    assert desk.run() is False  # the lease still protects the job
    desk.make_due()
    desk.run_all()
    assert len(desk.get(invoice_id).discrepancies) == 1
    events = [name for (name,) in desk.all("SELECT event_type FROM outbox ORDER BY id")]
    assert events == ["invoice.extracting", "invoice.matching", "invoice.investigating"]


def test_an_invoice_that_always_kills_the_worker_ends_in_failed(conn):
    desk = Desk(conn, make_invoice())
    invoice_id = desk.submit(as_pdf(make_invoice()))
    desk.run()

    def die():
        raise Killed

    desk.erp.before_answer = die
    for _ in range(5):
        desk.make_due()
        with pytest.raises(Killed):
            desk.run()
    desk.make_due()
    assert desk.run() is False
    assert desk.get(invoice_id).state is InvoiceState.FAILED


def test_a_worker_that_lost_its_job_saves_nothing(conn, connect):
    invoice = make_invoice(price="12.00")
    desk = Desk(conn, invoice)
    invoice_id = desk.submit(as_pdf(invoice))
    desk.run()
    other = connect()

    def be_overtaken():
        desk.erp.before_answer = lambda: None
        with other.transaction():
            other.execute("UPDATE jobs SET locked_until = now() - interval '1 second'")
        assert desk.run(other) is True

    desk.erp.before_answer = be_overtaken
    assert desk.run() is True
    assert len(desk.get(invoice_id).discrepancies) == 1
    assert len(desk.all("SELECT 1 FROM outbox WHERE event_type = 'invoice.investigating'")) == 1
    assert len(desk.all("SELECT 1 FROM jobs WHERE kind = 'investigate'")) == 1


def test_no_transaction_stays_open_during_slow_calls(conn):
    desk = Desk(conn, make_invoice())
    desk.submit(as_pdf(make_invoice()))
    desk.run()
    seen = []
    desk.erp.before_answer = lambda: seen.append(conn.info.transaction_status)
    desk.run()
    assert seen == [TransactionStatus.IDLE]


def test_an_idle_worker_leaves_no_transaction_open(conn):
    assert Desk(conn).run() is False
    assert conn.info.transaction_status is TransactionStatus.IDLE


def test_two_copies_compared_together_give_one_duplicate(conn, connect):
    invoice = make_invoice()
    desk = Desk(conn, invoice)
    ids = [desk.submit(as_pdf(invoice, "SUP-01")), desk.submit(as_pdf(invoice, "SUP-04"))]
    desk.run()
    desk.run()
    both_have_read_the_erp = threading.Barrier(2, timeout=5)
    desk.erp.before_answer = both_have_read_the_erp.wait
    threads = [threading.Thread(target=desk.run, args=[connect()]) for _ in ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert not any(thread.is_alive() for thread in threads)
    found = [[item.type for item in desk.get(invoice_id).discrepancies] for invoice_id in ids]
    assert sorted(found) == [[], [DiscrepancyType.DUPLICATE]]
