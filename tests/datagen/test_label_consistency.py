"""SPOILER WARNING.

Davi: do not open this file before finishing the matching rules in stage 2.
It recomputes the discrepancies from the documents, so it shows the solution.




















"""

import random
import re
from datetime import timedelta
from decimal import Decimal

import pytest

from datagen.dataset import build_dataset
from datagen.scenarios import BUILDERS, IdFactory, build_clean, build_multi
from datagen.world import build_world
from invoice_desk.domain.findings import Cause

WORLD = build_world(random.Random(1))


def _normalize(number):
    letters = "".join(re.findall(r"[a-z]+", number.lower()))
    return letters, int("".join(re.findall(r"\d+", number)))


def _content(invoice):
    lines = sorted((line.sku, line.quantity, line.unit_price) for line in invoice.lines)
    return invoice.po_number, lines, invoice.total


def _is_duplicate(invoice, posted):
    if _normalize(invoice.invoice_number) == _normalize(posted.invoice_number):
        return True
    age = abs(invoice.invoice_date - posted.invoice_date)
    return _content(invoice) == _content(posted) and age <= timedelta(days=90)


def recompute(invoice, purchase_order, receipts, posted_invoices):
    active = [p.invoice for p in posted_invoices if p.status == "posted"]
    if any(_is_duplicate(invoice, posted) for posted in active):
        return {("duplicate", None)}
    ordered = {line.sku: line for line in purchase_order.lines}
    found = set()
    for line in invoice.lines:
        if line.sku not in ordered:
            found.add(("unknown_item", line.sku))
            continue
        price = ordered[line.sku].unit_price
        if abs(line.unit_price - price) > price * Decimal("0.01"):
            found.add(("price", line.sku))
        accepted = sum(
            r.accepted_quantity for doc in receipts for r in doc.lines if r.sku == line.sku
        )
        billed = sum(
            p.quantity
            for old in active
            if old.po_number == invoice.po_number
            for p in old.lines
            if p.sku == line.sku
        )
        if line.quantity > accepted - billed:
            found.add(("quantity", line.sku))
    return found


@pytest.mark.parametrize("name", ["clean", "multi", *Cause])
def test_documents_show_exactly_the_labelled_discrepancies(name):
    build = {"clean": build_clean, "multi": build_multi, **BUILDERS}[name]
    for seed in range(60):
        rng = random.Random(seed)
        scenario = build(rng, WORLD, IdFactory(rng))
        expected = {(f.type.value, f.sku) for f in scenario.findings}
        actual = recompute(
            scenario.invoice,
            scenario.purchase_order,
            scenario.receipts,
            scenario.posted_invoices,
        )
        assert actual == expected


def test_labels_hold_against_the_whole_erp():
    erp, keys = build_dataset()
    orders = {po.po_number: po for po in erp.purchase_orders}
    suppliers = {s.name: s.supplier_id for s in erp.suppliers}
    for key in keys:
        invoice = key.invoice
        supplier_id = suppliers[invoice.supplier_name]
        actual = recompute(
            invoice,
            orders[invoice.po_number],
            [r for r in erp.receipts if r.po_number == invoice.po_number],
            [p for p in erp.posted_invoices if p.supplier_id == supplier_id],
        )
        assert actual == {(f.type.value, f.sku) for f in key.findings}, key.case_id
