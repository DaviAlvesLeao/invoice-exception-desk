"""What the application needs from the outside world."""

from typing import Any, Protocol

from invoice_desk.domain.models import PostedInvoice, PurchaseOrder, Receipt, Supplier


class TemporaryFailure(Exception):
    """An outside system did not answer now, but may answer later."""


class IncompleteAnswer(Exception):
    """The model answered, but the answer cannot be used."""


class ErpGateway(Protocol):
    def find_supplier(self, name: str) -> Supplier | None: ...

    def purchase_order(self, po_number: str) -> PurchaseOrder | None: ...

    def receipts(self, po_number: str) -> tuple[Receipt, ...]: ...

    def posted_invoices(self, supplier_id: str) -> tuple[PostedInvoice, ...]: ...


class StructuredModel(Protocol):
    def complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        """Return JSON text that should follow the schema."""
        ...
