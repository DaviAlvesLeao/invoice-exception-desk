"""Read-only, in-memory access to the ERP export."""

from pathlib import Path

from invoice_desk.domain.models import (
    Contract,
    Email,
    ErpData,
    PostedInvoice,
    PurchaseOrder,
    Receipt,
    Supplier,
)


class NotFoundError(LookupError):
    def __init__(self, kind: str, identifier: str) -> None:
        super().__init__(f"{kind} {identifier} not found")


class ErpStore:
    def __init__(self, data: ErpData) -> None:
        self._data = data
        self._supplier_ids = {supplier.supplier_id for supplier in data.suppliers}
        self._contracts = {contract.supplier_id: contract for contract in data.contracts}
        self._orders = {order.po_number: order for order in data.purchase_orders}
        self._emails = {email.email_id: email for email in data.emails}

    @classmethod
    def load(cls, path: Path) -> "ErpStore":
        if not path.is_file():
            raise FileNotFoundError(f"{path} does not exist. Run `make data` first.")
        return cls(ErpData.model_validate_json(path.read_text(encoding="utf-8")))

    def suppliers_named(self, name: str) -> list[Supplier]:
        wanted = name.strip().casefold()
        return [s for s in self._data.suppliers if s.name.casefold() == wanted]

    def contract(self, supplier_id: str) -> Contract:
        self._require_supplier(supplier_id)
        if supplier_id not in self._contracts:
            raise NotFoundError("contract for supplier", supplier_id)
        return self._contracts[supplier_id]

    def posted_invoices(self, supplier_id: str) -> list[PostedInvoice]:
        self._require_supplier(supplier_id)
        return [p for p in self._data.posted_invoices if p.supplier_id == supplier_id]

    def purchase_order(self, po_number: str) -> PurchaseOrder:
        if po_number not in self._orders:
            raise NotFoundError("purchase order", po_number)
        return self._orders[po_number]

    def receipts(self, po_number: str) -> list[Receipt]:
        self.purchase_order(po_number)
        return [r for r in self._data.receipts if r.po_number == po_number]

    def email(self, email_id: str) -> Email:
        if email_id not in self._emails:
            raise NotFoundError("email", email_id)
        return self._emails[email_id]

    def search_emails(self, supplier_id: str, query: str, limit: int) -> list[Email]:
        """Rank by how many search terms appear, then by most recent."""
        self._require_supplier(supplier_id)
        terms = set(query.casefold().split())
        ranked = []
        for email in self._data.emails:
            if email.supplier_id != supplier_id:
                continue
            text = f"{email.subject}\n{email.body}".casefold()
            score = sum(term in text for term in terms)
            if score:
                ranked.append((score, email.sent_at, email.email_id, email))
        ranked.sort(key=lambda entry: entry[:3], reverse=True)
        return [email for *_, email in ranked[:limit]]

    def _require_supplier(self, supplier_id: str) -> None:
        if supplier_id not in self._supplier_ids:
            raise NotFoundError("supplier", supplier_id)
