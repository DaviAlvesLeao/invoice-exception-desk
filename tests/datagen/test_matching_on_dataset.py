"""Runs the matching rules on every generated invoice and compares them with the answer key."""

from collections import Counter

from datagen.dataset import build_dataset
from invoice_desk.domain.matching import History, match_invoice


def test_rules_find_exactly_the_planted_discrepancies():
    erp, keys = build_dataset()
    orders = {order.po_number: order for order in erp.purchase_orders}
    supplier_ids = {supplier.name: supplier.supplier_id for supplier in erp.suppliers}
    missed, false_alarms, wrong_cases = Counter(), Counter(), 0
    for key in keys:
        invoice = key.invoice
        supplier_id = supplier_ids[invoice.supplier_name]
        result = match_invoice(
            invoice,
            orders[invoice.po_number],
            [receipt for receipt in erp.receipts if receipt.po_number == invoice.po_number],
            History(posted=tuple(p for p in erp.posted_invoices if p.supplier_id == supplier_id)),
        )
        actual = Counter((item.type.value, item.sku) for item in result)
        expected = Counter((finding.type.value, finding.sku) for finding in key.findings)
        missed.update(type_ for type_, _ in (expected - actual).elements())
        false_alarms.update(type_ for type_, _ in (actual - expected).elements())
        wrong_cases += actual != expected
    # Only totals are shown, so a failure does not give away a single answer.
    assert (wrong_cases, dict(missed), dict(false_alarms)) == (0, {}, {})
