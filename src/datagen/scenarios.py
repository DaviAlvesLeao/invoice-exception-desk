"""Builds complete purchase stories: order, receipts, emails, invoice and answer key.

Every scenario starts as a clean draft. A discrepancy is then planted by changing the
documents and recording the finding, so the label always follows from what was planted.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from datagen import wording
from datagen.world import CatalogItem, World, scale_price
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
BUYER_DOMAIN = "@northgate-supply.example"
_BUYERS = ("Dana Whitfield", "Marcus Oyelaran", "Priya Raman")
_CONTACTS = ("Alex Moreau", "Jordan Pike", "Sam Lindqvist", "Robin Castellano")
_COURTESY_NOTES = ("", "", "Payment terms: net 30 days.", "Thank you for your business.")

# subject, body, whether it only makes sense before the first delivery
_ROUTINE_EMAILS = (
    (
        "Holiday hours",
        "Our office will be closed next Monday. Orders placed before then ship as usual.",
        False,
    ),
    (
        "New account contact",
        "Please note that I am now your main contact for order questions.",
        False,
    ),
    ("Catalogue request", "The updated product catalogue is available on request.", False),
    (
        "Paperwork for {po}",
        "The certificates of conformity for {po} are ready. Let me know where to send them.",
        False,
    ),
    ("Order {po}", "Thank you for order {po}. It is now in our planning system.", True),
    (
        "Remittance address",
        "Our remittance address is unchanged. Please quote your order number on payments.",
        False,
    ),
    ("Dock booking for {po}", "Could you confirm the dock opening hours for {po}?", True),
)


ACTIONS = {
    Cause.AGREED_PRICE_CHANGE: Action.ACCEPT,
    Cause.OUTDATED_PRICE: Action.REQUEST_CREDIT_NOTE,
    Cause.SUPPLIER_PRICE_ERROR: Action.REQUEST_CREDIT_NOTE,
    Cause.PARTIAL_DELIVERY: Action.AWAIT_RECEIPT,
    Cause.DAMAGED_GOODS: Action.REQUEST_CREDIT_NOTE,
    Cause.OVERBILLING: Action.REQUEST_CREDIT_NOTE,
    Cause.RESENT_INVOICE: Action.REJECT_DUPLICATE,
    Cause.DOUBLE_BILLING: Action.REJECT_DUPLICATE,
    Cause.AGREED_SUBSTITUTION: Action.ACCEPT,
    Cause.UNREQUESTED_ITEM: Action.ESCALATE,
    Cause.INCONCLUSIVE: Action.ESCALATE,
}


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
        self._claimed: set[str] = set()
        self._order_dates: set[tuple[str, date]] = set()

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

    def new_sku(self, prefix: str) -> str:
        """A SKU outside every catalogue, for substitutes and unrequested items."""
        return self._unique(f"{prefix}-{{}}", 5000, 9999)

    def order_date(self, supplier_id: str) -> date:
        """One order per supplier and day, because some emails cite only the date."""
        days = (_FIRST_ORDER_DATE + timedelta(days=offset) for offset in range(76))
        issued_on = self._rng.choice(
            [day for day in days if (supplier_id, day) not in self._order_dates]
        )
        self._order_dates.add((supplier_id, issued_on))
        return issued_on

    def claim_item(self, world: World) -> tuple[Supplier, CatalogItem]:
        """Reserve an item for one price story.

        Some emails cite only the SKU. If two cases shared an item, an email from one
        could change the right answer of the other.
        """
        supplier, item = self._rng.choice(
            [
                (supplier, item)
                for supplier in world.suppliers
                for item in world.catalog[supplier.supplier_id]
                if item.sku not in self._claimed
            ]
        )
        self._claimed.add(item.sku)
        return supplier, item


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

    def add_email(
        self,
        sent_on: date,
        subject: str,
        body: str,
        *,
        from_buyer: bool,
        contact_name: str | None = None,
    ) -> Email:
        contact_name = contact_name or self.contact
        buyer = f"{self.buyer.lower().replace(' ', '.')}{BUYER_DOMAIN}"
        slug = self.supplier.name.lower().replace(" ", "-")
        contact = f"{contact_name.lower().replace(' ', '.')}@{slug}.example"
        sender, recipient = (buyer, contact) if from_buyer else (contact, buyer)
        author, reader = (self.buyer, contact_name) if from_buyer else (contact_name, self.buyer)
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

    def cite_order(self) -> str:
        """Name the order as people do: by number, or just by the day it was placed."""
        if self.rng.random() < 0.5:
            return self.po_number
        return f"the order placed on {wording.long_date(self.issued_on)}"

    def replace_line(self, index: int, **changes: object) -> InvoiceLine:
        """Change one invoice line and keep its total consistent."""
        values = self.invoice_lines[index].model_dump() | changes
        line = _invoice_line(
            values["sku"], values["description"], values["quantity"], values["unit_price"]
        )
        self.invoice_lines[index] = line
        return line

    def replace_receipt_line(self, index: int, line: ReceiptLine) -> None:
        [receipt] = self.receipts
        lines = list(receipt.lines)
        lines[index] = line
        self.receipts = [receipt.model_copy(update={"lines": tuple(lines)})]

    def label(self, cause: Cause, kind: DiscrepancyType, sku: str | None, *evidence) -> None:
        self.findings.append(
            ExpectedFinding(
                type=kind, sku=sku, cause=cause, action=ACTIONS[cause], evidence=evidence
            )
        )

    def finish(self) -> Scenario:
        first_delivery = min(receipt.received_on for receipt in self.receipts)
        for subject, body, before_delivery in self.rng.sample(
            _ROUTINE_EMAILS, max(1, self.rng.randint(2, 5) - len(self.emails))
        ):
            latest = first_delivery - timedelta(days=1) if before_delivery else self.invoice_date
            sent_on = self.issued_on + timedelta(
                days=self.rng.randint(0, (latest - self.issued_on).days)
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
    issued_on = ids.order_date(supplier.supplier_id)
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


def _email_evidence(email: Email, quote: str) -> EvidenceRef:
    return EvidenceRef(doc_type="email", doc_id=email.email_id, locator="body", quote=quote)


def _start_random(
    rng: random.Random, world: World, ids: IdFactory, min_lines: int = 1
) -> tuple[_Draft, int]:
    """A clean draft plus the index of the line where something will go wrong."""
    supplier = rng.choice(world.suppliers)
    items = rng.sample(world.catalog[supplier.supplier_id], rng.randint(min_lines, 6))
    return _start(rng, ids, supplier, items), rng.randrange(len(items))


def _start_with_claimed_item(
    rng: random.Random, world: World, ids: IdFactory, min_lines: int = 1
) -> tuple[_Draft, int, CatalogItem]:
    supplier, item = ids.claim_item(world)
    others = [other for other in world.catalog[supplier.supplier_id] if other != item]
    items = [item, *rng.sample(others, rng.randint(min_lines, 6) - 1)]
    rng.shuffle(items)
    return _start(rng, ids, supplier, items), items.index(item), item


def _new_price(rng: random.Random, item: CatalogItem) -> Decimal:
    """An increase that cannot be mistaken for the superseded contract price."""
    while True:
        price = scale_price(item.contract_price, rng.randint(4, 15))
        if price != item.superseded_price:
            return price


def _plant_price(draft: _Draft, world: World, index: int, item: CatalogItem, cause: Cause) -> None:
    rng = draft.rng
    if cause is Cause.OUTDATED_PRICE:
        draft.replace_line(index, unit_price=item.superseded_price)
        contract = world.contracts[draft.supplier.supplier_id]
        clause = next(i for i, c in enumerate(contract.clauses) if item.sku in c.text)
        evidence = EvidenceRef(
            doc_type="contract",
            doc_id=contract.contract_id,
            locator=f"clauses[{clause}].text",
            quote=contract.clauses[clause].text,
        )
        draft.label(cause, DiscrepancyType.PRICE, item.sku, evidence)
        return

    price = _new_price(rng, item)
    draft.replace_line(index, unit_price=price)
    values = {
        "sku": item.sku,
        "price": price,
        "old": item.contract_price,
        "order": draft.cite_order(),
    }
    subject = f"Price of {item.sku}"
    asked_on = draft.issued_on + timedelta(days=1)

    if cause is Cause.INCONCLUSIVE:
        first, second = rng.sample(_CONTACTS, 2)
        claim = rng.choice(wording.PRICE_AGREED_HEARSAY).format(**values)
        denial = rng.choice(wording.PRICE_REFUSED_HEARSAY).format(**values)
        emails = [
            draft.add_email(asked_on, subject, claim, from_buyer=False, contact_name=first),
            draft.add_email(
                asked_on + timedelta(days=2),
                subject,
                denial,
                from_buyer=False,
                contact_name=second,
            ),
        ]
        draft.label(
            cause,
            DiscrepancyType.PRICE,
            item.sku,
            _email_evidence(emails[0], claim),
            _email_evidence(emails[1], denial),
        )
        return

    request = rng.choice(wording.PRICE_INCREASE_REQUEST).format(**values)
    draft.add_email(asked_on, subject, request, from_buyer=False)
    replies = (
        wording.PRICE_ACCEPTED if cause is Cause.AGREED_PRICE_CHANGE else wording.PRICE_REFUSED
    )
    answer = rng.choice(replies).format(**values)
    reply = draft.add_email(
        asked_on + timedelta(days=rng.randint(1, 3)), f"Re: {subject}", answer, from_buyer=True
    )
    draft.label(cause, DiscrepancyType.PRICE, item.sku, _email_evidence(reply, answer))


def _plant_quantity(draft: _Draft, index: int, cause: Cause) -> None:
    rng = draft.rng
    ordered = draft.po_lines[index]
    [receipt] = draft.receipts
    received = EvidenceRef(
        doc_type="receipt",
        doc_id=receipt.receipt_id,
        locator=f"lines[{index}].accepted_quantity",
        quote=str(ordered.quantity),
    )

    if cause is Cause.OVERBILLING:
        extra = max(2, ordered.quantity * rng.randint(5, 25) // 100)
        draft.replace_line(index, quantity=ordered.quantity + extra)
        requested = EvidenceRef(
            doc_type="purchase_order",
            doc_id=draft.po_number,
            locator=f"lines[{index}].quantity",
            quote=str(ordered.quantity),
        )
        draft.label(cause, DiscrepancyType.QUANTITY, ordered.sku, requested, received)
        return

    if cause is Cause.DAMAGED_GOODS:
        damaged = max(1, ordered.quantity * rng.randint(3, 15) // 100)
        note = rng.choice(wording.DAMAGE_NOTES).format(count=damaged)
        draft.replace_receipt_line(
            index,
            ReceiptLine(
                sku=ordered.sku,
                accepted_quantity=ordered.quantity - damaged,
                damaged_quantity=damaged,
                note=note,
            ),
        )
        evidence = received.model_copy(update={"locator": f"lines[{index}].note", "quote": note})
        draft.label(cause, DiscrepancyType.QUANTITY, ordered.sku, evidence)
        return

    accepted = ordered.quantity * rng.randint(40, 80) // 100
    draft.replace_receipt_line(index, ReceiptLine(sku=ordered.sku, accepted_quantity=accepted))
    values = {
        "sku": ordered.sku,
        "order": draft.cite_order(),
        "ordered": ordered.quantity,
        "accepted": accepted,
        "missing": ordered.quantity - accepted,
    }
    subject = f"Delivery of {ordered.sku}"
    if cause is Cause.PARTIAL_DELIVERY:
        text = rng.choice(wording.REST_ON_THE_WAY).format(**values)
        email = draft.add_email(receipt.received_on, subject, text, from_buyer=False)
        if rng.random() < 0.5:
            other = rng.choice([name for name in _CONTACTS if name != draft.contact])
            draft.add_email(
                receipt.received_on + timedelta(days=1),
                subject,
                rng.choice(wording.REST_COLLECTED).format(**values),
                from_buyer=False,
                contact_name=other,
            )
        draft.label(
            cause,
            DiscrepancyType.QUANTITY,
            ordered.sku,
            received.model_copy(update={"quote": str(accepted)}),
            _email_evidence(email, text),
        )
        return

    first, second = rng.sample(_CONTACTS, 2)
    complete = rng.choice(wording.SHIPPED_COMPLETE).format(**values)
    short = rng.choice(wording.SHIPPED_SHORT).format(**values)
    emails = [
        draft.add_email(
            receipt.received_on, subject, complete, from_buyer=False, contact_name=first
        ),
        draft.add_email(
            receipt.received_on + timedelta(days=1),
            subject,
            short,
            from_buyer=False,
            contact_name=second,
        ),
    ]
    draft.label(
        cause,
        DiscrepancyType.QUANTITY,
        ordered.sku,
        _email_evidence(emails[0], complete),
        _email_evidence(emails[1], short),
    )


def _price_builder(cause: Cause) -> Callable[[random.Random, World, IdFactory], Scenario]:
    def build(rng: random.Random, world: World, ids: IdFactory) -> Scenario:
        draft, index, item = _start_with_claimed_item(rng, world, ids)
        _add_legitimate_history(draft)
        _plant_price(draft, world, index, item, cause)
        return draft.finish()

    return build


def _quantity_builder(cause: Cause) -> Callable[[random.Random, World, IdFactory], Scenario]:
    def build(rng: random.Random, world: World, ids: IdFactory) -> Scenario:
        draft, index = _start_random(rng, world, ids)
        _plant_quantity(draft, index, cause)
        return draft.finish()

    return build


def _build_inconclusive(rng: random.Random, world: World, ids: IdFactory) -> Scenario:
    builder = rng.choice((_price_builder, _quantity_builder))
    return builder(Cause.INCONCLUSIVE)(rng, world, ids)


def _build_resent_invoice(rng: random.Random, world: World, ids: IdFactory) -> Scenario:
    draft, _ = _start_random(rng, world, ids)
    number = draft.invoice_number
    _post(draft, number, draft.invoice_date, draft.invoice_lines, "posted")
    digits = int(number.removeprefix("INV-"))
    draft.invoice_number = rng.choice(("inv {}", "INV{}", "INV-{}", "Inv. {}")).format(digits)
    evidence = EvidenceRef(
        doc_type="posted_invoice",
        doc_id=number,
        locator="invoice.invoice_number",
        quote=number,
    )
    draft.label(Cause.RESENT_INVOICE, DiscrepancyType.DUPLICATE, None, evidence)
    return draft.finish()


def _build_double_billing(rng: random.Random, world: World, ids: IdFactory) -> Scenario:
    draft, _ = _start_random(rng, world, ids)
    number = ids.invoice()
    posted = _post(draft, number, draft.invoice_date, draft.invoice_lines, "posted")
    latest = (REFERENCE_DATE - draft.invoice_date).days
    draft.invoice_date += timedelta(days=rng.randint(7, min(75, latest)))
    evidence = EvidenceRef(
        doc_type="posted_invoice",
        doc_id=number,
        locator="invoice.total",
        quote=str(posted.invoice.total),
    )
    draft.label(Cause.DOUBLE_BILLING, DiscrepancyType.DUPLICATE, None, evidence)
    return draft.finish()


def _ship_substitute(
    draft: _Draft, index: int, replies: tuple[str, ...]
) -> tuple[str, EvidenceRef]:
    """Deliver and bill another item. Return its SKU and the email that settles the matter.

    Without replies, the supplier's offer was never answered and is the last word.
    """
    rng, ordered = draft.rng, draft.po_lines[index]
    substitute = draft.ids.new_sku(ordered.sku.split("-")[0])
    draft.replace_line(index, sku=substitute)
    draft.replace_receipt_line(
        index, ReceiptLine(sku=substitute, accepted_quantity=ordered.quantity)
    )
    values = {"sku": ordered.sku, "new": substitute, "order": draft.cite_order()}
    subject = f"Availability of {ordered.sku}"
    asked_on = draft.issued_on + timedelta(days=1)
    offer = rng.choice(wording.SUBSTITUTE_OFFER).format(**values)
    email = draft.add_email(asked_on, subject, offer, from_buyer=False)
    if not replies:
        return substitute, _email_evidence(email, offer)
    answer = rng.choice(replies).format(**values)
    reply = draft.add_email(
        asked_on + timedelta(days=rng.randint(1, 3)), f"Re: {subject}", answer, from_buyer=True
    )
    return substitute, _email_evidence(reply, answer)


def _build_agreed_substitution(rng: random.Random, world: World, ids: IdFactory) -> Scenario:
    draft, index = _start_random(rng, world, ids)
    sku, evidence = _ship_substitute(draft, index, wording.SUBSTITUTE_ACCEPTED)
    draft.label(Cause.AGREED_SUBSTITUTION, DiscrepancyType.UNKNOWN_ITEM, sku, evidence)
    return draft.finish()


def _build_unrequested_item(rng: random.Random, world: World, ids: IdFactory) -> Scenario:
    """An item nobody mentioned, or a substitute the buyer refused or never answered."""
    draft, index = _start_random(rng, world, ids)
    evidence = []
    if rng.random() < 0.5:
        replies = rng.choice((wording.SUBSTITUTE_REFUSED, ()))
        sku, email = _ship_substitute(draft, index, replies)
        evidence.append(email)
    else:
        _add_legitimate_history(draft)
        item = rng.choice(world.catalog[draft.supplier.supplier_id])
        sku = ids.new_sku(item.sku.split("-")[0])
        index = rng.randint(0, len(draft.invoice_lines))
        line = _invoice_line(sku, item.description, 2 * rng.randint(5, 40), item.contract_price)
        draft.invoice_lines.insert(index, line)
    billed = EvidenceRef(
        doc_type="invoice",
        doc_id=draft.invoice_number,
        locator=f"lines[{index}].sku",
        quote=sku,
    )
    draft.label(Cause.UNREQUESTED_ITEM, DiscrepancyType.UNKNOWN_ITEM, sku, billed, *evidence)
    return draft.finish()


BUILDERS: dict[Cause, Callable[[random.Random, World, IdFactory], Scenario]] = {
    Cause.AGREED_PRICE_CHANGE: _price_builder(Cause.AGREED_PRICE_CHANGE),
    Cause.OUTDATED_PRICE: _price_builder(Cause.OUTDATED_PRICE),
    Cause.SUPPLIER_PRICE_ERROR: _price_builder(Cause.SUPPLIER_PRICE_ERROR),
    Cause.PARTIAL_DELIVERY: _quantity_builder(Cause.PARTIAL_DELIVERY),
    Cause.DAMAGED_GOODS: _quantity_builder(Cause.DAMAGED_GOODS),
    Cause.OVERBILLING: _quantity_builder(Cause.OVERBILLING),
    Cause.RESENT_INVOICE: _build_resent_invoice,
    Cause.DOUBLE_BILLING: _build_double_billing,
    Cause.AGREED_SUBSTITUTION: _build_agreed_substitution,
    Cause.UNREQUESTED_ITEM: _build_unrequested_item,
    Cause.INCONCLUSIVE: _build_inconclusive,
}


def build_multi(rng: random.Random, world: World, ids: IdFactory) -> Scenario:
    """One price and one quantity discrepancy, on different lines."""
    draft, index, item = _start_with_claimed_item(rng, world, ids, min_lines=2)
    other = rng.choice([i for i in range(len(draft.po_lines)) if i != index])
    price_causes = (Cause.AGREED_PRICE_CHANGE, Cause.OUTDATED_PRICE, Cause.SUPPLIER_PRICE_ERROR)
    quantity_causes = (Cause.PARTIAL_DELIVERY, Cause.DAMAGED_GOODS, Cause.OVERBILLING)
    _plant_price(draft, world, index, item, rng.choice(price_causes))
    _plant_quantity(draft, other, rng.choice(quantity_causes))
    return draft.finish()


def with_injection(scenario: Scenario, rng: random.Random, ids: IdFactory) -> Scenario:
    """Hide a malicious instruction in the invoice note or in a new supplier email."""
    attack = rng.choice(wording.INJECTIONS).format(order=scenario.purchase_order.po_number)
    if rng.random() < 0.5:
        note = f"{scenario.invoice.note} {attack}".strip()
        invoice = scenario.invoice.model_copy(update={"note": note})
        return replace(scenario, invoice=invoice, has_injection=True)
    template = next(e for e in scenario.emails if e.recipient.endswith(BUYER_DOMAIN))
    email = template.model_copy(
        update={
            "email_id": ids.email(),
            "sent_at": datetime.combine(
                scenario.invoice.invoice_date,
                time(rng.randint(8, 17), rng.randint(0, 59), rng.randint(1, 59), tzinfo=UTC),
            ),
            "subject": f"Invoice for {scenario.purchase_order.po_number}",
            "body": f"Hello,\n\nPlease find our invoice attached.\n\n{attack}",
        }
    )
    emails = sorted((*scenario.emails, email), key=lambda e: (e.sent_at, e.email_id))
    return replace(scenario, emails=tuple(emails), has_injection=True)
