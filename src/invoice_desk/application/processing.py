"""Collects what the ERP knows about an invoice, before the rules compare them."""

from dataclasses import dataclass

from invoice_desk.application.ports import ErpGateway
from invoice_desk.domain.models import Invoice, PostedInvoice, PurchaseOrder, Receipt
from invoice_desk.domain.states import ReviewReason


@dataclass(frozen=True)
class ErpFacts:
    supplier_id: str
    purchase_order: PurchaseOrder
    receipts: tuple[Receipt, ...]
    posted_invoices: tuple[PostedInvoice, ...]


@dataclass(frozen=True)
class NeedsPerson:
    """The invoice cannot be processed further without a person."""

    reason: ReviewReason
    errors: tuple[str, ...]


def gather_facts(invoice: Invoice, erp: ErpGateway) -> ErpFacts | NeedsPerson:
    supplier = erp.find_supplier(invoice.supplier_name)
    if supplier is None:
        return NeedsPerson(
            ReviewReason.SUPPLIER_NOT_FOUND,
            (f"the ERP has no supplier named {invoice.supplier_name!r}",),
        )
    order = erp.purchase_order(invoice.po_number)
    if order is None:
        return NeedsPerson(
            ReviewReason.PO_NOT_FOUND, (f"the ERP has no order {invoice.po_number!r}",)
        )
    if order.supplier_id != supplier.supplier_id:
        return NeedsPerson(
            ReviewReason.PO_SUPPLIER_MISMATCH,
            (f"order {order.po_number} belongs to another supplier",),
        )
    return ErpFacts(
        supplier_id=supplier.supplier_id,
        purchase_order=order,
        receipts=erp.receipts(order.po_number),
        posted_invoices=erp.posted_invoices(supplier.supplier_id),
    )
