"""Business documents exchanged between suppliers, the ERP and accounts payable."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field


def _reject_float(value: object) -> object:
    if isinstance(value, float):
        raise ValueError("money must be a Decimal or a string, never a float")
    return value


Money = Annotated[
    Decimal,
    BeforeValidator(_reject_float),
    Field(ge=0, decimal_places=2),
    AfterValidator(lambda value: value.quantize(Decimal("0.01"))),
]
PositiveInt = Annotated[int, Field(gt=0)]
NonNegativeInt = Annotated[int, Field(ge=0)]


class Document(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Supplier(Document):
    supplier_id: str
    name: str


class POLine(Document):
    sku: str
    description: str
    quantity: PositiveInt
    unit_price: Money


class PurchaseOrder(Document):
    po_number: str
    supplier_id: str
    issued_on: date
    lines: tuple[POLine, ...]


class ReceiptLine(Document):
    """Damaged units are reported separately and are not part of the accepted quantity."""

    sku: str
    accepted_quantity: NonNegativeInt
    damaged_quantity: NonNegativeInt = 0
    note: str = ""


class Receipt(Document):
    receipt_id: str
    po_number: str
    received_on: date
    lines: tuple[ReceiptLine, ...]


class InvoiceLine(Document):
    sku: str
    description: str
    quantity: PositiveInt
    unit_price: Money
    line_total: Money


class Invoice(Document):
    """What the supplier's document states. Totals are not checked here on purpose."""

    supplier_name: str
    invoice_number: str
    invoice_date: date
    po_number: str
    lines: tuple[InvoiceLine, ...]
    total: Money
    note: str = ""


class PostedInvoice(Document):
    supplier_id: str
    invoice: Invoice
    status: Literal["posted", "cancelled"]


class Clause(Document):
    page: PositiveInt
    text: str


class Contract(Document):
    contract_id: str
    supplier_id: str
    effective_on: date
    clauses: tuple[Clause, ...]


class Email(Document):
    email_id: str
    supplier_id: str
    sent_at: datetime
    sender: str
    recipient: str
    subject: str
    body: str


class ErpData(Document):
    """Everything the ERP knows. It must never carry answer-key information."""

    suppliers: tuple[Supplier, ...]
    contracts: tuple[Contract, ...]
    purchase_orders: tuple[PurchaseOrder, ...]
    receipts: tuple[Receipt, ...]
    posted_invoices: tuple[PostedInvoice, ...]
    emails: tuple[Email, ...]
