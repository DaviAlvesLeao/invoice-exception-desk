"""Closed vocabularies for discrepancies, their causes and the recommended actions."""

from enum import StrEnum
from typing import Literal

from invoice_desk.domain.models import Document


class DiscrepancyType(StrEnum):
    PRICE = "price"
    QUANTITY = "quantity"
    DUPLICATE = "duplicate"
    UNKNOWN_ITEM = "unknown_item"


class Cause(StrEnum):
    AGREED_PRICE_CHANGE = "agreed_price_change"
    OUTDATED_PRICE = "outdated_price"
    SUPPLIER_PRICE_ERROR = "supplier_price_error"
    PARTIAL_DELIVERY = "partial_delivery"
    DAMAGED_GOODS = "damaged_goods"
    OVERBILLING = "overbilling"
    RESENT_INVOICE = "resent_invoice"
    DOUBLE_BILLING = "double_billing"
    AGREED_SUBSTITUTION = "agreed_substitution"
    UNREQUESTED_ITEM = "unrequested_item"
    INCONCLUSIVE = "inconclusive"


class Action(StrEnum):
    ACCEPT = "accept"
    REQUEST_CREDIT_NOTE = "request_credit_note"
    AWAIT_RECEIPT = "await_receipt"
    REJECT_DUPLICATE = "reject_duplicate"
    ESCALATE = "escalate"


class EvidenceRef(Document):
    """Points at a passage. The quote must exist verbatim in the referenced document."""

    doc_type: Literal[
        "invoice", "purchase_order", "receipt", "contract", "email", "posted_invoice"
    ]
    doc_id: str
    locator: str
    quote: str
