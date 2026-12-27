"""Builds complete purchase stories: order, receipts, emails, invoice and answer key.

Every scenario starts as a clean draft. A discrepancy is then planted by changing the
documents and recording the finding, so the label always follows from what was planted.
"""

import random
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from datagen.world import CatalogItem, World
from invoice_desk.domain.findings import Action, Cause, DiscrepancyType, EvidenceRef
from invoice_desk.domain.models import (
    Document,
    Email,
    Invoice,
    InvoiceLine,
    POLine,
    PostedInvoice,
    PurchaseOrder,
    Receipt,
    ReceiptLine,
    Supplier,
)

REFERENCE_DATE = date(2026, 6, 30)
_FIRST_ORDER_DATE = date(2026, 3, 2)
_BUYERS = ("Dana Whitfield", "Marcus Oyelaran", "Priya Raman")
_CONTACTS = ("Alex Moreau", "Jordan Pike", "Sam Lindqvist", "Robin Castellano")
_COURTESY_NOTES = ("", "", "Payment terms: net 30 days.", "Thank you for your business.")

_ROUTINE_EMAILS = (
    (
        "Holiday hours",
        "Our office will be closed next Monday. Orders placed before then ship as usual.",
    ),
    ("New account contact", "Please note that I am now your main contact for order questions."),
    ("Catalogue request", "The updated product catalogue is available on request."),
    (
        "Paperwork for {po}",
        "The certificates of conformity for {po} are ready. Let me know where to send them.",
    ),
    ("Order {po}", "Thank you for order {po}. It is now in our planning system."),
    (
        "Remittance address",
        "Our remittance address is unchanged. Please quote your order number on payments.",
    ),
    ("Dock booking for {po}", "Could you confirm the dock opening hours for {po}?"),
)


class ExpectedFinding(Document):
    """One planted discrepancy. `sku` is None when it concerns the whole invoice."""

    type: DiscrepancyType
    sku: str | None
    cause: Cause
    action: Action
    evidence: tuple[EvidenceRef, ...]


@dataclass(frozen=True)
class Scenario:
    invoice: Invoice
    supplier_id: str
    purchase_order: PurchaseOrder
    receipts: tuple[Receipt, ...]
    posted_invoices: tuple[PostedInvoice, ...]
    emails: tuple[Email, ...]
    findings: tuple[ExpectedFinding, ...]
    has_injection: bool = False


class IdFactory:
    """Hands out unique identifiers in random order, so an ID never hints at the cause."""

    def __init__(self, rng: random.Random) -> None:
        self._rng = rng
        self._used: set[str] = set()

    def _unique(self, template: str, low: int, high: int) -> str:
        while True:
            value = template.format(self._rng.randint(low, high))
            if value not in self._used:
                self._used.add(value)
                return value

    def po(self) -> str:
        return self._unique("PO-{}", 10000, 99999)

    def invoice(self) -> str:
        return self._unique("INV-{:06d}", 1000, 99999)

    def receipt(self) -> str:
        return self._unique("GR-{}", 10000, 99999)

    def email(self) -> str:
        return self._unique("EML-{}", 10000, 99999)


@dataclass
class _Draft:
    """A purchase that went exactly as ordered, open for a discrepancy to be planted."""

    rng: random.Random
    ids: IdFactory
    supplier: Supplier
    po_number: str
    issued_on: date
    invoice_date: date
    po_lines: list[POLine]
    invoice_lines: list[InvoiceLine]
    receipts: list[Receipt]
    posted: list[PostedInvoice] = field(default_factory=list)
    emails: list[Email] = field(default_factory=list)
    findings: list[ExpectedFinding] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.invoice_number = self.ids.invoice()
        self.buyer = self.rng.choice(_BUYERS)
        self.contact = self.rng.choice(_CONTACTS)
        self.note = self.rng.choice(_COURTESY_NOTES)

    def add_email(self, sent_on: date, subject: str, body: str, *, from_buyer: bool) -> Email:
        buyer = f"{self.buyer.lower().replace(' ', '.')}@northgate-supply.example"
        slug = self.supplier.name.lower().replace(" ", "-")
        contact = f"{self.contact.lower().replace(' ', '.')}@{slug}.example"
        sender, recipient = (buyer, contact) if from_buyer else (contact, buyer)
        author, reader = (self.buyer, self.contact) if from_buyer else (self.contact, self.buyer)
        moment = time(self.rng.randint(8, 17), self.rng.randint(0, 59), tzinfo=UTC)
        email = Email(
            email_id=self.ids.email(),
            supplier_id=self.supplier.supplier_id,
            sent_at=datetime.combine(min(sent_on, REFERENCE_DATE), moment),
            sender=sender,
            recipient=recipient,
            subject=subject,
            body=f"Hi {reader.split()[0]},\n\n{body}\n\nRegards,\n{author}",
        )
        self.emails.append(email)
        return email

    def make_invoice(self, number: str, on: date, lines: list[InvoiceLine], note: str) -> Invoice:
        return Invoice(
            supplier_name=self.supplier.name,
            invoice_number=number,
            invoice_date=on,
            po_number=self.po_number,
            lines=tuple(lines),
            total=sum((line.line_total for line in lines), Decimal("0.00")),
            note=note,
        )

    def finish(self) -> Scenario:
        for subject, body in self.rng.sample(
            _ROUTINE_EMAILS, max(1, self.rng.randint(2, 5) - len(self.emails))
        ):
            sent_on = self.issued_on + timedelta(
                days=self.rng.randint(0, (self.invoice_date - self.issued_on).days)
            )
            self.add_email(
                sent_on,
                subject.format(po=self.po_number),
                body.format(po=self.po_number),
                from_buyer=False,
            )
        return Scenario(
            invoice=self.make_invoice(
                self.invoice_number, self.invoice_date, self.invoice_lines, self.note
            ),
            supplier_id=self.supplier.supplier_id,
            purchase_order=PurchaseOrder(
                po_number=self.po_number,
                supplier_id=self.supplier.supplier_id,
                issued_on=self.issued_on,
                lines=tuple(self.po_lines),
            ),
            receipts=tuple(self.receipts),
            posted_invoices=tuple(self.posted),
            emails=tuple(sorted(self.emails, key=lambda email: (email.sent_at, email.email_id))),
            findings=tuple(self.findings),
        )


def _invoice_line(sku: str, description: str, quantity: int, price: Decimal) -> InvoiceLine:
    return InvoiceLine(
        sku=sku,
        description=description,
        quantity=quantity,
        unit_price=price,
        line_total=quantity * price,
    )


def _start(
    rng: random.Random, ids: IdFactory, supplier: Supplier, items: list[CatalogItem]
) -> _Draft:
    issued_on = _FIRST_ORDER_DATE + timedelta(days=rng.randint(0, 75))
    received_on = issued_on + timedelta(days=rng.randint(5, 18))
    po_number = ids.po()
    po_lines = [
        POLine(
            sku=item.sku,
            description=item.description,
            quantity=2 * rng.randint(10, 100),
            unit_price=item.contract_price,
        )
        for item in items
    ]
    return _Draft(
        rng=rng,
        ids=ids,
        supplier=supplier,
        po_number=po_number,
        issued_on=issued_on,
        invoice_date=received_on + timedelta(days=rng.randint(1, 7)),
        po_lines=po_lines,
        invoice_lines=[
            _invoice_line(line.sku, line.description, line.quantity, line.unit_price)
            for line in po_lines
        ],
        receipts=[
            Receipt(
                receipt_id=ids.receipt(),
                po_number=po_number,
                received_on=received_on,
                lines=tuple(
                    ReceiptLine(sku=line.sku, accepted_quantity=line.quantity) for line in po_lines
                ),
            )
        ],
    )


def _split_delivery(draft: _Draft) -> dict[str, int]:
    """Turn the single delivery into two and return what arrived in the first one."""
    share = draft.rng.choice((30, 40, 60, 70))
    first = {line.sku: line.quantity * share // 100 for line in draft.po_lines}
    [receipt] = draft.receipts
    second_date = receipt.received_on + timedelta(days=draft.rng.randint(4, 9))
    draft.receipts = [
        receipt.model_copy(
            update={
                "lines": tuple(
                    ReceiptLine(sku=sku, accepted_quantity=quantity)
                    for sku, quantity in first.items()
                )
            }
        ),
        Receipt(
            receipt_id=draft.ids.receipt(),
            po_number=draft.po_number,
            received_on=second_date,
            lines=tuple(
                ReceiptLine(sku=line.sku, accepted_quantity=line.quantity - first[line.sku])
                for line in draft.po_lines
            ),
        ),
    ]
    draft.invoice_date = second_date + timedelta(days=draft.rng.randint(1, 5))
    return first


def _bill_first_delivery(draft: _Draft) -> None:
    """Two deliveries, two invoices: the first is already posted, this one bills the rest."""
    first = _split_delivery(draft)
    earlier = [
        _invoice_line(line.sku, line.description, first[line.sku], line.unit_price)
        for line in draft.po_lines
    ]
    draft.invoice_lines = [
        _invoice_line(line.sku, line.description, line.quantity - first[line.sku], line.unit_price)
        for line in draft.po_lines
    ]
    _post(draft, draft.ids.invoice(), draft.receipts[0].received_on, earlier, "posted")


def _reissue_cancelled(draft: _Draft) -> None:
    """An identical invoice exists, but it was cancelled, so this one is legitimate."""
    _post(
        draft,
        draft.ids.invoice(),
        draft.receipts[0].received_on,
        draft.invoice_lines,
        "cancelled",
    )


def _post(
    draft: _Draft, number: str, on: date, lines: list[InvoiceLine], status: str
) -> PostedInvoice:
    posted = PostedInvoice(
        supplier_id=draft.supplier.supplier_id,
        invoice=draft.make_invoice(number, on, lines, ""),
        status=status,
    )
    draft.posted.append(posted)
    return posted


def _add_legitimate_history(draft: _Draft) -> None:
    """Give some purchases a history that looks unusual but is perfectly fine."""
    history = draft.rng.choices(
        (None, _split_delivery, _bill_first_delivery, _reissue_cancelled), (55, 15, 15, 15)
    )[0]
    if history:
        history(draft)


def build_clean(rng: random.Random, world: World, ids: IdFactory) -> Scenario:
    supplier = rng.choice(world.suppliers)
    items = rng.sample(world.catalog[supplier.supplier_id], rng.randint(1, 6))
    draft = _start(rng, ids, supplier, items)
    _add_legitimate_history(draft)
    return draft.finish()
