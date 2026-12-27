"""Renders invoices as PDFs, with one distinct layout per supplier."""

import io
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Flowable, Paragraph, SimpleDocTemplate, Spacer, Table

from invoice_desk.domain.models import Invoice, InvoiceLine

_WIDTH = A4[0] - 36 * mm
_COLUMN_WIDTHS = {"sku": 25, "description": 62, "quantity": 20, "unit_price": 33, "line_total": 34}

Template = Literal["classic", "band", "grid", "letter"]
MoneyStyle = Literal["dollar", "code", "plain", "european"]


@dataclass(frozen=True)
class Layout:
    template: Template
    colour: str
    columns: tuple[str, ...]
    headings: tuple[str, str, str, str, str]  # sku, description, quantity, price, amount
    number_label: str
    date_label: str
    po_label: str
    total_label: str
    date_format: str
    money_style: MoneyStyle

    def format_date(self, value: date) -> str:
        return value.strftime(self.date_format)

    def format_money(self, value: Decimal) -> str:
        text = f"{value:,.2f}"
        if self.money_style == "dollar":
            return f"${text}"
        if self.money_style == "code":
            return f"USD {text}"
        if self.money_style == "european":
            return text.translate(str.maketrans(",.", ".,"))
        return text


_STANDARD = ("sku", "description", "quantity", "unit_price", "line_total")
_QUANTITY_FIRST = ("quantity", "sku", "description", "unit_price", "line_total")
_DESCRIPTION_FIRST = ("description", "sku", "unit_price", "quantity", "line_total")

_WORDS_A = ("Item", "Description", "Qty", "Unit price", "Amount")
_WORDS_B = ("SKU", "Product", "Quantity", "Price", "Line total")
_WORDS_C = ("Part no.", "Details", "Units", "Rate", "Net")

# fmt: off
_LAYOUTS = {
    "SUP-01": Layout("classic", "#1f4e79", _STANDARD, _WORDS_A,
                     "Invoice no.", "Date", "PO", "Total due", "%d %B %Y", "dollar"),
    "SUP-02": Layout("band", "#2e6b4f", _QUANTITY_FIRST, _WORDS_B,
                     "Invoice #", "Issued", "Purchase Order", "Total", "%B %d, %Y", "code"),
    "SUP-03": Layout("grid", "#444444", _STANDARD, _WORDS_C,
                     "Document", "Invoice date", "Your ref.", "Amount due", "%Y-%m-%d", "plain"),
    "SUP-04": Layout("letter", "#7a4b1e", _DESCRIPTION_FIRST, _WORDS_A,
                     "Invoice", "Dated", "Order ref.", "Balance", "%d %B %Y", "dollar"),
    "SUP-05": Layout("band", "#8c2f39", _STANDARD, _WORDS_C,
                     "Invoice no.", "Date", "Your ref.", "Total due", "%d-%b-%Y", "european"),
    "SUP-06": Layout("classic", "#3d3d6b", _QUANTITY_FIRST, _WORDS_A,
                     "Number", "Issue date", "Purchase Order", "Invoice total", "%Y-%m-%d", "code"),
    "SUP-07": Layout("grid", "#5b5b2a", _DESCRIPTION_FIRST, _WORDS_B,
                     "Invoice #", "Date", "PO", "Total", "%B %d, %Y", "dollar"),
    "SUP-08": Layout("letter", "#b35900", _STANDARD, _WORDS_B,
                     "Invoice", "Issued", "Customer PO", "Total due", "%d-%b-%Y", "code"),
    "SUP-09": Layout("classic", "#0f5e63", _DESCRIPTION_FIRST, _WORDS_C,
                     "Document", "Date", "Your ref.", "Amount due", "%d %B %Y", "european"),
    "SUP-10": Layout("band", "#4a3b76", _DESCRIPTION_FIRST, _WORDS_A,
                     "Invoice no.", "Invoice date", "PO", "Total", "%Y-%m-%d", "plain"),
}
# fmt: on


def layout_for(supplier_id: str) -> Layout:
    return _LAYOUTS[supplier_id]


def _style(size: float = 9, **options: object) -> ParagraphStyle:
    return ParagraphStyle(
        "text", fontName="Helvetica", fontSize=size, leading=size * 1.3, **options
    )


def _bold(size: float, **options: object) -> ParagraphStyle:
    return ParagraphStyle(
        "bold", fontName="Helvetica-Bold", fontSize=size, leading=size * 1.25, **options
    )


def render_invoice(invoice: Invoice, layout: Layout) -> bytes:
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=18 * mm,
        title=f"Invoice {invoice.invoice_number}",
        author=invoice.supplier_name,
        invariant=1,
    )

    def footer(canvas, _document) -> None:
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#666666"))
        canvas.drawCentredString(A4[0] / 2, 10 * mm, f"Page {canvas.getPageNumber()}")

    story = [
        *_HEADERS[layout.template](invoice, layout),
        Spacer(1, 7 * mm),
        _line_table(invoice, layout),
        Spacer(1, 4 * mm),
        _total_table(invoice, layout),
    ]
    if layout.money_style in ("plain", "european"):
        story.append(Paragraph("All amounts in US dollars.", _style(8, alignment=TA_RIGHT)))
    if invoice.note:
        story += [Spacer(1, 6 * mm), Paragraph(escape(invoice.note), _style())]
    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


def _fields(invoice: Invoice, layout: Layout) -> list[tuple[str, str]]:
    return [
        (layout.number_label, invoice.invoice_number),
        (layout.date_label, layout.format_date(invoice.invoice_date)),
        (layout.po_label, invoice.po_number),
    ]


def _field_table(invoice: Invoice, layout: Layout, **options: object) -> Table:
    return Table(
        _fields(invoice, layout),
        colWidths=(30 * mm, 42 * mm),
        style=[
            ("FONT", (0, 0), (0, -1), "Helvetica-Bold", 9),
            ("FONT", (1, 0), (1, -1), "Helvetica", 9),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
        ],
        **options,
    )


def _bill_to() -> Paragraph:
    return Paragraph("<b>Bill to</b><br/>Northgate Supply Co.<br/>Accounts Payable", _style())


def _classic_header(invoice: Invoice, layout: Layout) -> list[Flowable]:
    name = Paragraph(escape(invoice.supplier_name), _bold(17, textColor=layout.colour))
    left = [name, Spacer(1, 5 * mm), _bill_to()]
    return [
        Table(
            [[left, _field_table(invoice, layout)]],
            colWidths=(_WIDTH - 76 * mm, 76 * mm),
            style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (0, 0), 0)],
        )
    ]


def _band_header(invoice: Invoice, layout: Layout) -> list[Flowable]:
    band = Table(
        [
            [
                Paragraph(escape(invoice.supplier_name), _bold(16, textColor=colors.white)),
                Paragraph("INVOICE", _bold(16, textColor=colors.white, alignment=TA_RIGHT)),
            ]
        ],
        colWidths=(_WIDTH * 0.65, _WIDTH * 0.35),
        style=[
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(layout.colour)),
            ("TOPPADDING", (0, 0), (-1, -1), 9),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 11),
        ],
    )
    cells = [
        Paragraph(f"<b>{escape(label)}</b><br/>{escape(value)}", _style())
        for label, value in _fields(invoice, layout)
    ]
    return [band, Spacer(1, 5 * mm), Table([[*cells, _bill_to()]], colWidths=[_WIDTH / 4] * 4)]


def _grid_header(invoice: Invoice, layout: Layout) -> list[Flowable]:
    fields = _fields(invoice, layout)
    grid = Table(
        [[label for label, _ in fields], [value for _, value in fields]],
        colWidths=[_WIDTH / 3] * 3,
        style=[
            ("GRID", (0, 0), (-1, -1), 0.6, colors.HexColor(layout.colour)),
            ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8),
            ("FONT", (0, 1), (-1, 1), "Helvetica", 10),
        ],
    )
    title = Paragraph(f"INVOICE - {escape(invoice.supplier_name)}", _bold(14))
    return [title, Spacer(1, 5 * mm), grid, Spacer(1, 4 * mm), _bill_to()]


def _letter_header(invoice: Invoice, layout: Layout) -> list[Flowable]:
    return [
        Paragraph(
            escape(invoice.supplier_name),
            _bold(18, textColor=layout.colour, alignment=TA_RIGHT),
        ),
        Spacer(1, 6 * mm),
        _bill_to(),
        Spacer(1, 6 * mm),
        _field_table(invoice, layout, hAlign="LEFT"),
        Spacer(1, 4 * mm),
        Paragraph("Please find below the charges for goods supplied.", _style()),
    ]


_HEADERS: dict[Template, Callable[[Invoice, Layout], list[Flowable]]] = {
    "classic": _classic_header,
    "band": _band_header,
    "grid": _grid_header,
    "letter": _letter_header,
}


def _cell(line: InvoiceLine, column: str, layout: Layout) -> str | Paragraph:
    value = getattr(line, column)
    if column == "description":
        return Paragraph(escape(value), _style(8.5))
    if column in ("unit_price", "line_total"):
        return layout.format_money(value)
    return str(value)


def _line_table(invoice: Invoice, layout: Layout) -> Table:
    colour = colors.HexColor(layout.colour)
    headings = dict(zip(_STANDARD, layout.headings, strict=True))
    rows = [[headings[column] for column in layout.columns]]
    rows += [[_cell(line, column, layout) for column in layout.columns] for line in invoice.lines]
    style = [
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8.5),
        ("FONT", (0, 1), (-1, -1), "Helvetica", 8.5),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, 0), (-1, 0), 1, colour),
    ]
    for index, column in enumerate(layout.columns):
        if column in ("quantity", "unit_price", "line_total"):
            style.append(("ALIGN", (index, 0), (index, -1), "RIGHT"))
    if layout.template == "grid":
        style.append(("GRID", (0, 0), (-1, -1), 0.4, colour))
    elif layout.template == "band":
        style += [
            ("BACKGROUND", (0, 0), (-1, 0), colour),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), (colors.white, colors.HexColor("#f2f2f2"))),
        ]
    else:
        style.append(("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.HexColor("#bbbbbb")))
    return Table(
        rows,
        colWidths=[_COLUMN_WIDTHS[column] * mm for column in layout.columns],
        repeatRows=1,
        style=style,
    )


def _total_table(invoice: Invoice, layout: Layout) -> Table:
    return Table(
        [[layout.total_label, layout.format_money(invoice.total)]],
        colWidths=(35 * mm, 42 * mm),
        hAlign="RIGHT",
        style=[
            ("FONT", (0, 0), (-1, -1), "Helvetica-Bold", 11),
            ("ALIGN", (1, 0), (1, 0), "RIGHT"),
            ("LINEABOVE", (0, 0), (-1, 0), 1, colors.HexColor(layout.colour)),
        ],
    )
