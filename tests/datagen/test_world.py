import random
from datetime import date
from decimal import Decimal

import pytest

from datagen.scenarios import IdFactory, build_clean
from datagen.world import build_world

REFERENCE_DATE = date(2026, 6, 30)


@pytest.fixture(scope="module")
def world():
    return build_world(random.Random(1))


@pytest.fixture(scope="module")
def clean_scenarios(world):
    rng = random.Random(2)
    ids = IdFactory(rng)
    return [build_clean(rng, world, ids) for _ in range(50)]


def test_ten_suppliers_with_unique_names_and_skus(world):
    assert len(world.suppliers) == 10
    assert len({s.name for s in world.suppliers}) == 10
    skus = [item.sku for items in world.catalog.values() for item in items]
    assert len(skus) == len(set(skus))


def test_contract_states_prices_and_dates_of_every_item(world):
    for supplier in world.suppliers:
        contract = world.contracts[supplier.supplier_id]
        for item in world.catalog[supplier.supplier_id]:
            [clause] = [c.text for c in contract.clauses if item.sku in c.text]
            assert f"USD {item.contract_price}" in clause
            assert f"USD {item.superseded_price}" in clause
            assert contract.effective_on.isoformat() in clause


def test_superseded_prices_are_clearly_higher(world):
    for items in world.catalog.values():
        for item in items:
            assert item.superseded_price > item.contract_price * Decimal("1.02")


def test_same_seed_builds_the_same_world(world):
    assert build_world(random.Random(1)) == world
    assert build_world(random.Random(9)) != world


def test_clean_invoices_match_their_documents(clean_scenarios):
    for scenario in clean_scenarios:
        invoice = scenario.invoice
        assert scenario.findings == ()
        assert invoice.po_number == scenario.purchase_order.po_number
        assert sum(line.line_total for line in invoice.lines) == invoice.total
        prices = {line.sku: line.unit_price for line in scenario.purchase_order.lines}
        for line in invoice.lines:
            assert line.line_total == line.quantity * line.unit_price
            assert line.unit_price == prices[line.sku]
            accepted = sum(
                r.accepted_quantity
                for receipt in scenario.receipts
                for r in receipt.lines
                if r.sku == line.sku
            )
            billed = sum(
                p.quantity
                for posted in scenario.posted_invoices
                if posted.status == "posted"
                for p in posted.invoice.lines
                if p.sku == line.sku
            )
            assert line.quantity <= accepted - billed


def test_clean_scenarios_have_the_planned_shape(clean_scenarios):
    for scenario in clean_scenarios:
        assert 1 <= len(scenario.purchase_order.lines) <= 6
        assert 2 <= len(scenario.emails) <= 5
        assert scenario.purchase_order.issued_on <= scenario.invoice.invoice_date
        assert scenario.invoice.invoice_date <= REFERENCE_DATE
        assert all(e.sent_at.date() <= REFERENCE_DATE for e in scenario.emails)


def test_clean_scenarios_include_confusing_but_legitimate_histories(clean_scenarios):
    assert any(len(s.receipts) == 2 for s in clean_scenarios)
    statuses = {p.status for s in clean_scenarios for p in s.posted_invoices}
    assert statuses == {"posted", "cancelled"}


def test_ids_are_unique(clean_scenarios):
    for values in (
        [s.purchase_order.po_number for s in clean_scenarios],
        [e.email_id for s in clean_scenarios for e in s.emails],
        [r.receipt_id for s in clean_scenarios for r in s.receipts],
    ):
        assert len(values) == len(set(values))
