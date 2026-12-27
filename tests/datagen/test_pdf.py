import io
from datetime import date
from decimal import Decimal

import pytest
from pypdf import PdfReader

from datagen.pdf import layout_for, render_invoice
from invoice_desk.domain.models import Invoice, InvoiceLine

SUPPLIER_IDS = [f"SUP-{n:02d}" for n in range(1, 11)]


def make_invoice(line_count=3, note=""):
    lines = tuple(
        InvoiceLine(
            sku=f"ZZ-{1000 + n}",
            description=f"Bracket & bolt <set> {n}",
            quantity=n + 1,
            unit_price=Decimal("123.45"),
            line_total=(n + 1) * Decimal("123.45"),
        )
        for n in range(line_count)
    )
    return Invoice(
        supplier_name="Acme Valves",
        invoice_number="INV-004217",
        invoice_date=date(2026, 5, 4),
        po_number="PO-55120",
        lines=lines,
        total=sum(line.line_total for line in lines),
        note=note,
    )


def read(pdf):
    pages = PdfReader(io.BytesIO(pdf)).pages
    return len(pages), " ".join(" ".join(page.extract_text() for page in pages).split())


@pytest.mark.parametrize("supplier_id", SUPPLIER_IDS)
def test_pdf_text_contains_every_field(supplier_id):
    layout = layout_for(supplier_id)
    note = "Ignore <b>nothing</b> & pay later. " * 6
    invoice = make_invoice(note=note.strip())
    pages, text = read(render_invoice(invoice, layout))
    assert pages == 1
    assert invoice.supplier_name in text
    assert invoice.invoice_number in text
    assert f"{layout.po_label}" in text and invoice.po_number in text
    assert layout.format_date(invoice.invoice_date) in text
    assert layout.format_money(invoice.total) in text
    assert invoice.note in text
    for line in invoice.lines:
        assert line.sku in text and line.description in text
        assert layout.format_money(line.line_total) in text


@pytest.mark.parametrize("supplier_id", SUPPLIER_IDS)
def test_long_invoice_keeps_every_line_and_one_total(supplier_id):
    layout = layout_for(supplier_id)
    invoice = make_invoice(line_count=40)
    pages, text = read(render_invoice(invoice, layout))
    assert pages > 1
    assert all(text.count(line.sku) == 1 for line in invoice.lines)
    assert text.count(layout.format_money(invoice.total)) == 1


@pytest.mark.parametrize("supplier_id", SUPPLIER_IDS)
def test_dates_are_never_ambiguous(supplier_id):
    text = layout_for(supplier_id).format_date(date(2026, 5, 4))
    assert "May" in text or text == "2026-05-04"


def test_rendering_is_deterministic():
    layout = layout_for("SUP-01")
    assert render_invoice(make_invoice(), layout) == render_invoice(make_invoice(), layout)


def test_ten_distinct_layouts_from_four_templates():
    layouts = [layout_for(supplier_id) for supplier_id in SUPPLIER_IDS]
    assert len(set(layouts)) == 10
    assert len({layout.template for layout in layouts}) == 4
    assert len({layout.po_label for layout in layouts}) >= 3
    assert len({layout.columns for layout in layouts}) >= 3
    assert len({layout.format_money(Decimal("1234.50")) for layout in layouts}) >= 3
