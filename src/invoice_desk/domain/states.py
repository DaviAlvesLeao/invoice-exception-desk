"""The life of an invoice inside the desk."""

from enum import StrEnum


class InvoiceState(StrEnum):
    RECEIVED = "received"
    EXTRACTING = "extracting"
    MATCHING = "matching"
    INVESTIGATING = "investigating"
    NEEDS_REVIEW = "needs_review"
    REVIEWED = "reviewed"
    FAILED = "failed"


class ReviewReason(StrEnum):
    """Why an invoice reached a person without an investigation."""

    NO_DISCREPANCIES = "no_discrepancies"
    INVALID_EXTRACTION = "invalid_extraction"
    SUPPLIER_NOT_FOUND = "supplier_not_found"
    PO_NOT_FOUND = "po_not_found"
    PO_SUPPLIER_MISMATCH = "po_supplier_mismatch"


class InvalidTransition(ValueError):
    def __init__(self, current: InvoiceState, target: InvoiceState) -> None:
        super().__init__(f"an invoice cannot go from {current.value} to {target.value}")


_NEXT: dict[InvoiceState, frozenset[InvoiceState]] = {
    InvoiceState.RECEIVED: frozenset({InvoiceState.EXTRACTING, InvoiceState.FAILED}),
    InvoiceState.EXTRACTING: frozenset(
        {InvoiceState.MATCHING, InvoiceState.NEEDS_REVIEW, InvoiceState.FAILED}
    ),
    InvoiceState.MATCHING: frozenset(
        {InvoiceState.INVESTIGATING, InvoiceState.NEEDS_REVIEW, InvoiceState.FAILED}
    ),
    InvoiceState.INVESTIGATING: frozenset({InvoiceState.NEEDS_REVIEW, InvoiceState.FAILED}),
    # A person may correct the fields and ask for a new comparison.
    InvoiceState.NEEDS_REVIEW: frozenset({InvoiceState.REVIEWED, InvoiceState.MATCHING}),
    InvoiceState.REVIEWED: frozenset(),
    InvoiceState.FAILED: frozenset(
        {InvoiceState.EXTRACTING, InvoiceState.MATCHING, InvoiceState.INVESTIGATING}
    ),
}


def advance(current: InvoiceState, target: InvoiceState) -> InvoiceState:
    if target not in _NEXT[current]:
        raise InvalidTransition(current, target)
    return target
