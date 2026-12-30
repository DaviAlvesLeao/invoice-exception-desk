"""Compares an invoice with its order, its receipts and the supplier's earlier invoices."""

import re
from collections.abc import Sequence
from datetime import timedelta
from decimal import Decimal

from invoice_desk.domain.findings import DiscrepancyType
from invoice_desk.domain.models import (
    Document,
    Invoice,
    InvoiceLine,
    Money,
    PositiveInt,
    PostedInvoice,
    PurchaseOrder,
    Receipt,
)


class MatchingLimits(Document):
    price_tolerance: Decimal = Decimal("0.01")
    duplicate_window_days: PositiveInt = 90

    @property
    def duplicate_window(self) -> timedelta:
        return timedelta(days=self.duplicate_window_days)


class History(Document):
    """Earlier invoices of the same supplier.

    `posted` comes from the ERP and may include cancelled ones. `in_progress` is still inside
    the desk: it can reveal a duplicate, but uses no received quantity.
    """

    posted: tuple[PostedInvoice, ...] = ()
    in_progress: tuple[Invoice, ...] = ()


class Discrepancy(Document):
    """`sku` is None when the whole invoice is concerned, as with a duplicate."""

    type: DiscrepancyType
    sku: str | None
    amount_at_risk: Money
    duplicate_of: str | None = None


def normalize_invoice_number(number: str) -> str:
    """Give the same text for every way a supplier may write one invoice number."""
    parts = re.findall(r"[A-Z]+|[0-9]+", number.upper())
    clean = []
    for part in parts:
        if part.isdigit():
            clean.append(str(int(part)))  # drops the leading zeros
        else:
            clean.append(part)
    # The dash keeps the groups apart, so INV-1-23 and INV-12-3 stay different.
    return "-".join(clean)


def match_invoice(
    invoice: Invoice,
    purchase_order: PurchaseOrder,
    receipts: Sequence[Receipt],
    history: History,
    limits: MatchingLimits = MatchingLimits(),  # noqa: B008
) -> tuple[Discrepancy, ...]:
    """List what does not add up, in the order the items appear on the invoice."""
    # Cancelled invoices are ignored everywhere: they were never charged.
    charged = [earlier.invoice for earlier in history.posted if earlier.status == "posted"]

    # A duplicate should not be paid at all, so its prices and quantities do not matter.
    for earlier in (*charged, *history.in_progress):
        if _is_duplicate(invoice, earlier, limits):
            return (
                Discrepancy(
                    type=DiscrepancyType.DUPLICATE,
                    sku=None,
                    amount_at_risk=invoice.total,
                    duplicate_of=earlier.invoice_number,
                ),
            )

    agreed_prices = {line.sku: line.unit_price for line in purchase_order.lines}
    found = []
    for sku, lines in _lines_by_item(invoice).items():
        if sku not in agreed_prices:
            found.append(_unknown_item(sku, lines))
            continue  # without an agreed price there is nothing else to compare
        available = _received(sku, receipts) - _billed(sku, invoice.po_number, charged)
        found.append(_price(sku, lines, agreed_prices[sku], limits))
        found.append(_quantity(sku, lines, available))
    return tuple(item for item in found if item is not None)


def _is_duplicate(invoice: Invoice, earlier: Invoice, limits: MatchingLimits) -> bool:
    same_number = normalize_invoice_number(invoice.invoice_number) == normalize_invoice_number(
        earlier.invoice_number
    )
    days_apart = abs(invoice.invoice_date - earlier.invoice_date)
    same_content = _content(invoice) == _content(earlier)
    return same_number or (same_content and days_apart <= limits.duplicate_window)


def _content(invoice: Invoice) -> tuple:
    """What is being charged, whatever the order of the lines."""
    lines = sorted((line.sku, line.quantity, line.unit_price) for line in invoice.lines)
    return invoice.po_number, lines, invoice.total


def _lines_by_item(invoice: Invoice) -> dict[str, list[InvoiceLine]]:
    """One item may be split over several lines, which must be judged together."""
    items: dict[str, list[InvoiceLine]] = {}
    for line in invoice.lines:
        items.setdefault(line.sku, []).append(line)
    return items


def _received(sku: str, receipts: Sequence[Receipt]) -> int:
    """Units accepted in good condition, over all deliveries."""
    return sum(
        line.accepted_quantity for receipt in receipts for line in receipt.lines if line.sku == sku
    )


def _billed(sku: str, po_number: str, charged: Sequence[Invoice]) -> int:
    """Units of this order that earlier invoices already charged."""
    return sum(
        line.quantity
        for earlier in charged
        if earlier.po_number == po_number
        for line in earlier.lines
        if line.sku == sku
    )


def _unknown_item(sku: str, lines: Sequence[InvoiceLine]) -> Discrepancy:
    amount = sum((line.line_total for line in lines), Decimal(0))
    return Discrepancy(type=DiscrepancyType.UNKNOWN_ITEM, sku=sku, amount_at_risk=amount)


def _price(
    sku: str, lines: Sequence[InvoiceLine], agreed: Decimal, limits: MatchingLimits
) -> Discrepancy | None:
    allowed = agreed * limits.price_tolerance
    wrong = [line for line in lines if abs(line.unit_price - agreed) > allowed]
    if not wrong:
        return None
    overcharge = sum(((line.unit_price - agreed) * line.quantity for line in wrong), Decimal(0))
    return Discrepancy(
        type=DiscrepancyType.PRICE, sku=sku, amount_at_risk=max(overcharge, Decimal(0))
    )


def _quantity(sku: str, lines: Sequence[InvoiceLine], available: int) -> Discrepancy | None:
    """The units that fit come from the first lines, so the excess is charged at the last ones."""
    left = max(available, 0)
    amount = Decimal(0)
    excess = 0
    for line in lines:
        covered = min(line.quantity, left)
        left -= covered
        excess += line.quantity - covered
        amount += (line.quantity - covered) * line.unit_price
    if excess == 0:
        return None
    return Discrepancy(type=DiscrepancyType.QUANTITY, sku=sku, amount_at_risk=amount)
