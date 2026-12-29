"""Compares an invoice with its order, its receipts and the supplier's earlier invoices."""

from collections.abc import Sequence
from datetime import timedelta
from decimal import Decimal

from invoice_desk.domain.findings import DiscrepancyType
from invoice_desk.domain.models import (
    Document,
    Invoice,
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
    raise NotImplementedError


def match_invoice(
    invoice: Invoice,
    purchase_order: PurchaseOrder,
    receipts: Sequence[Receipt],
    history: History,
    limits: MatchingLimits = MatchingLimits(),  # noqa: B008
) -> tuple[Discrepancy, ...]:
    """List what does not add up, in the order the items appear on the invoice."""
    raise NotImplementedError
