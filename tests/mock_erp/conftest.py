from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from invoice_desk.domain.models import (
    Clause,
    Contract,
    Email,
    ErpData,
    Invoice,
    InvoiceLine,
    POLine,
    PostedInvoice,
    PurchaseOrder,
    Receipt,
    ReceiptLine,
    Supplier,
)


def _email(email_id, supplier_id, day, subject, body):
    return Email(
        email_id=email_id,
        supplier_id=supplier_id,
        sent_at=datetime(2026, 5, day, 9, tzinfo=UTC),
        sender="sam@supplier.example",
        recipient="dana@northgate-supply.example",
        subject=subject,
        body=body,
    )


@pytest.fixture
def erp_data():
    price = Decimal("10.00")
    invoice = Invoice(
        supplier_name="Acme Valves",
        invoice_number="INV-000001",
        invoice_date=date(2026, 5, 10),
        po_number="PO-1",
        lines=(
            InvoiceLine(
                sku="AV-1000", description="Valve", quantity=5, unit_price=price, line_total=50
            ),
        ),
        total=Decimal("50.00"),
    )
    return ErpData(
        suppliers=(
            Supplier(supplier_id="SUP-01", name="Acme Valves"),
            Supplier(supplier_id="SUP-02", name="Borealis Fasteners"),
        ),
        contracts=(
            Contract(
                contract_id="CTR-01",
                supplier_id="SUP-01",
                effective_on=date(2026, 1, 5),
                clauses=(Clause(page=1, text="AV-1000: unit price USD 10.00"),),
            ),
        ),
        purchase_orders=tuple(
            PurchaseOrder(
                po_number=number,
                supplier_id="SUP-01",
                issued_on=date(2026, 5, 1),
                lines=(POLine(sku="AV-1000", description="Valve", quantity=5, unit_price=price),),
            )
            for number in ("PO-1", "PO-2")
        ),
        receipts=(
            Receipt(
                receipt_id="GR-1",
                po_number="PO-1",
                received_on=date(2026, 5, 8),
                lines=(ReceiptLine(sku="AV-1000", accepted_quantity=5),),
            ),
        ),
        posted_invoices=(PostedInvoice(supplier_id="SUP-01", invoice=invoice, status="posted"),),
        emails=(
            _email("EML-1", "SUP-01", 2, "Price of AV-1000", "New price for PO-1"),
            _email("EML-2", "SUP-01", 4, "Holiday hours", "We ship PO-1 before the break"),
            _email("EML-3", "SUP-01", 6, "Remittance", "Nothing changed for PO-1"),
            _email("EML-4", "SUP-02", 7, "Price update", "Price for PO-1 at Borealis"),
        ),
    )


@pytest.fixture
def data_path(erp_data, tmp_path):
    path = tmp_path / "erp.json"
    path.write_text(erp_data.model_dump_json(), encoding="utf-8")
    return path
