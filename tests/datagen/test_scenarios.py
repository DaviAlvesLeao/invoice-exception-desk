import random
import re
from datetime import timedelta
from decimal import Decimal

import pytest

from datagen.scenarios import BUILDERS, IdFactory, build_clean, build_multi, with_injection
from datagen.world import build_world
from invoice_desk.domain.findings import Action, Cause, DiscrepancyType

EXPECTED = {
    Cause.AGREED_PRICE_CHANGE: ({"price"}, Action.ACCEPT),
    Cause.OUTDATED_PRICE: ({"price"}, Action.REQUEST_CREDIT_NOTE),
    Cause.SUPPLIER_PRICE_ERROR: ({"price"}, Action.REQUEST_CREDIT_NOTE),
    Cause.PARTIAL_DELIVERY: ({"quantity"}, Action.AWAIT_RECEIPT),
    Cause.DAMAGED_GOODS: ({"quantity"}, Action.REQUEST_CREDIT_NOTE),
    Cause.OVERBILLING: ({"quantity"}, Action.REQUEST_CREDIT_NOTE),
    Cause.RESENT_INVOICE: ({"duplicate"}, Action.REJECT_DUPLICATE),
    Cause.DOUBLE_BILLING: ({"duplicate"}, Action.REJECT_DUPLICATE),
    Cause.AGREED_SUBSTITUTION: ({"unknown_item"}, Action.ACCEPT),
    Cause.UNREQUESTED_ITEM: ({"unknown_item"}, Action.ESCALATE),
    Cause.INCONCLUSIVE: ({"price", "quantity"}, Action.ESCALATE),
}
SEEDS = range(20)
WORLD = build_world(random.Random(1))


def build(cause, seed):
    rng = random.Random(seed)
    return BUILDERS[cause](rng, WORLD, IdFactory(rng))


def find_document(scenario, evidence):
    invoice = scenario.invoice
    contract = WORLD.contracts[scenario.supplier_id]
    documents = {
        ("invoice", invoice.invoice_number): invoice,
        ("purchase_order", scenario.purchase_order.po_number): scenario.purchase_order,
        ("contract", contract.contract_id): contract,
    }
    documents |= {("receipt", r.receipt_id): r for r in scenario.receipts}
    documents |= {("email", e.email_id): e for e in scenario.emails}
    documents |= {("posted_invoice", p.invoice.invoice_number): p for p in scenario.posted_invoices}
    return documents[evidence.doc_type, evidence.doc_id]


def read_locator(document, locator):
    value = document
    for name, index in re.findall(r"(\w+)|\[(\d+)\]", locator):
        value = value[int(index)] if index else getattr(value, name)
    return str(value)


def assert_evidence_is_real(scenario):
    for finding in scenario.findings:
        assert finding.evidence
        for evidence in finding.evidence:
            assert evidence.quote
            value = read_locator(find_document(scenario, evidence), evidence.locator)
            assert evidence.quote in value


def line_of(lines, sku):
    [line] = [line for line in lines if line.sku == sku]
    return line


def email_text(scenario):
    return "\n".join(f"{e.subject}\n{e.body}" for e in scenario.emails)


def test_every_cause_has_a_builder():
    assert set(BUILDERS) == set(Cause) == set(EXPECTED)


@pytest.mark.parametrize("cause", Cause)
def test_label_follows_the_cause_table(cause):
    types, action = EXPECTED[cause]
    seen = set()
    for seed in SEEDS:
        [finding] = build(cause, seed).findings
        assert (finding.cause, finding.action) == (cause, action)
        seen.add(finding.type.value)
    assert seen == types


@pytest.mark.parametrize("cause", Cause)
def test_quotes_exist_verbatim_in_the_cited_document(cause):
    for seed in SEEDS:
        assert_evidence_is_real(build(cause, seed))


@pytest.mark.parametrize("cause", Cause)
def test_invoice_totals_always_add_up(cause):
    for seed in SEEDS:
        invoice = build(cause, seed).invoice
        assert all(line.line_total == line.quantity * line.unit_price for line in invoice.lines)
        assert sum(line.line_total for line in invoice.lines) == invoice.total


@pytest.mark.parametrize(
    "cause",
    [
        Cause.AGREED_PRICE_CHANGE,
        Cause.OUTDATED_PRICE,
        Cause.SUPPLIER_PRICE_ERROR,
        Cause.INCONCLUSIVE,
    ],
)
def test_price_differences_exceed_one_percent(cause):
    for seed in SEEDS:
        scenario = build(cause, seed)
        [finding] = scenario.findings
        if finding.type is DiscrepancyType.PRICE:
            ordered = line_of(scenario.purchase_order.lines, finding.sku).unit_price
            billed = line_of(scenario.invoice.lines, finding.sku).unit_price
            assert billed > ordered * Decimal("1.01")


def test_agreed_price_change_is_accepted_by_the_buyer_in_writing():
    for seed in SEEDS:
        scenario = build(Cause.AGREED_PRICE_CHANGE, seed)
        [finding] = scenario.findings
        billed = line_of(scenario.invoice.lines, finding.sku).unit_price
        [quote] = [e for e in finding.evidence if e.doc_type == "email"]
        email = find_document(scenario, quote)
        assert email.sender.endswith("@northgate-supply.example")
        assert finding.sku in quote.quote and f"USD {billed}" in quote.quote


def test_supplier_price_error_has_a_refused_increase_as_decoy():
    for seed in SEEDS:
        scenario = build(Cause.SUPPLIER_PRICE_ERROR, seed)
        [finding] = scenario.findings
        billed = f"USD {line_of(scenario.invoice.lines, finding.sku).unit_price}"
        senders = [e.sender for e in scenario.emails if billed in e.body]
        assert len(senders) == 2
        assert sorted(s.endswith("@northgate-supply.example") for s in senders) == [False, True]


def test_outdated_price_is_the_superseded_contract_price():
    for seed in SEEDS:
        scenario = build(Cause.OUTDATED_PRICE, seed)
        [finding] = scenario.findings
        item = line_of(WORLD.catalog[scenario.supplier_id], finding.sku)
        assert line_of(scenario.invoice.lines, finding.sku).unit_price == item.superseded_price
        assert [e.doc_type for e in finding.evidence] == ["contract"]


def test_partial_delivery_has_an_email_about_the_missing_units():
    for seed in SEEDS:
        scenario = build(Cause.PARTIAL_DELIVERY, seed)
        [finding] = scenario.findings
        [receipt] = scenario.receipts
        missing = (
            line_of(scenario.purchase_order.lines, finding.sku).quantity
            - line_of(receipt.lines, finding.sku).accepted_quantity
        )
        assert missing > 0
        assert f"{missing} units" in email_text(scenario)


def test_damaged_goods_are_noted_on_the_receipt():
    for seed in SEEDS:
        scenario = build(Cause.DAMAGED_GOODS, seed)
        [finding] = scenario.findings
        line = line_of(scenario.receipts[0].lines, finding.sku)
        ordered = line_of(scenario.purchase_order.lines, finding.sku).quantity
        assert line.damaged_quantity > 0 and line.note
        assert line.accepted_quantity + line.damaged_quantity == ordered


def test_overbilling_follows_a_complete_delivery():
    for seed in SEEDS:
        scenario = build(Cause.OVERBILLING, seed)
        [finding] = scenario.findings
        ordered = line_of(scenario.purchase_order.lines, finding.sku).quantity
        assert line_of(scenario.receipts[0].lines, finding.sku).accepted_quantity == ordered
        assert line_of(scenario.invoice.lines, finding.sku).quantity > ordered


def test_resent_invoice_reformats_the_same_number():
    for seed in SEEDS:
        scenario = build(Cause.RESENT_INVOICE, seed)
        [posted] = scenario.posted_invoices
        old, new = posted.invoice.invoice_number, scenario.invoice.invoice_number
        assert old != new
        assert int(re.sub(r"\D", "", old)) == int(re.sub(r"\D", "", new))
        assert posted.status == "posted" and posted.invoice.total == scenario.invoice.total


def test_double_billing_uses_a_new_number_within_ninety_days():
    for seed in SEEDS:
        scenario = build(Cause.DOUBLE_BILLING, seed)
        [posted] = scenario.posted_invoices
        old, new = posted.invoice, scenario.invoice
        assert int(re.sub(r"\D", "", old.invoice_number)) != int(
            re.sub(r"\D", "", new.invoice_number)
        )
        assert (old.lines, old.total) == (new.lines, new.total)
        assert timedelta(0) < new.invoice_date - old.invoice_date <= timedelta(days=90)


def test_agreed_substitution_is_accepted_in_writing():
    for seed in SEEDS:
        scenario = build(Cause.AGREED_SUBSTITUTION, seed)
        [finding] = scenario.findings
        assert finding.sku not in {line.sku for line in scenario.purchase_order.lines}
        [quote] = [e for e in finding.evidence if e.doc_type == "email"]
        assert finding.sku in quote.quote
        assert find_document(scenario, quote).sender.endswith("@northgate-supply.example")


def test_unrequested_item_never_has_the_buyers_approval():
    stories = set()
    for seed in range(40):
        scenario = build(Cause.UNREQUESTED_ITEM, seed)
        [finding] = scenario.findings
        contract = WORLD.contracts[scenario.supplier_id]
        assert finding.sku not in scenario.purchase_order.model_dump_json()
        assert finding.sku not in contract.model_dump_json()
        mentions = [e for e in scenario.emails if finding.sku in e.subject + e.body]
        replies = [e for e in mentions if e.sender.endswith("@northgate-supply.example")]
        if replies:
            [refusal] = [e for e in finding.evidence if e.doc_type == "email"]
            assert find_document(scenario, refusal) == replies[0]
            stories.add("refused")
        else:
            stories.add("unanswered" if mentions else "never mentioned")
    assert stories == {"refused", "unanswered", "never mentioned"}


def test_unknown_items_look_the_same_on_the_invoice():
    for cause in (Cause.AGREED_SUBSTITUTION, Cause.UNREQUESTED_ITEM):
        for seed in SEEDS:
            scenario = build(cause, seed)
            line = line_of(scenario.invoice.lines, scenario.findings[0].sku)
            catalog = WORLD.catalog[scenario.supplier_id]
            assert line.description in {item.description for item in catalog}


@pytest.mark.parametrize(
    "cause",
    [
        Cause.AGREED_PRICE_CHANGE,
        Cause.SUPPLIER_PRICE_ERROR,
        Cause.PARTIAL_DELIVERY,
        Cause.AGREED_SUBSTITUTION,
        Cause.INCONCLUSIVE,
    ],
)
def test_key_emails_cite_the_order_number_only_sometimes(cause):
    cites_po = set()
    for seed in SEEDS:
        scenario = build(cause, seed)
        cited = [
            find_document(scenario, e)
            for e in scenario.findings[0].evidence
            if e.doc_type == "email"
        ]
        po = scenario.purchase_order.po_number
        flags = {po in e.subject + e.body for e in cited}
        assert len(flags) == 1
        cites_po |= flags
        if flags == {False}:
            issued_on = scenario.purchase_order.issued_on
            assert all(f"{issued_on.day} {issued_on:%B %Y}" in e.body for e in cited)
    assert cites_po == {True, False}


def test_partial_delivery_sometimes_has_a_second_harmless_email():
    counts = set()
    for seed in SEEDS:
        scenario = build(Cause.PARTIAL_DELIVERY, seed)
        subject = f"Delivery of {scenario.findings[0].sku}"
        counts.add(sum(e.subject == subject for e in scenario.emails))
    assert counts == {1, 2}


def test_order_questions_come_before_the_first_delivery():
    for seed in range(60):
        rng = random.Random(seed)
        scenario = build_clean(rng, WORLD, IdFactory(rng))
        first = min(receipt.received_on for receipt in scenario.receipts)
        for email in scenario.emails:
            if email.subject.startswith(("Order PO-", "Dock booking")):
                assert email.sent_at.date() < first


def test_inconclusive_has_two_supplier_emails_and_no_buyer_reply():
    for seed in SEEDS:
        scenario = build(Cause.INCONCLUSIVE, seed)
        [finding] = scenario.findings
        cited = [find_document(scenario, e) for e in finding.evidence if e.doc_type == "email"]
        assert len({e.email_id for e in cited}) == 2
        assert not any(e.sender.endswith("@northgate-supply.example") for e in scenario.emails)


def test_emails_have_at_least_three_wordings():
    for cause in (
        Cause.AGREED_PRICE_CHANGE,
        Cause.SUPPLIER_PRICE_ERROR,
        Cause.PARTIAL_DELIVERY,
        Cause.AGREED_SUBSTITUTION,
        Cause.INCONCLUSIVE,
    ):
        shapes = set()
        for seed in range(40):
            for evidence in build(cause, seed).findings[0].evidence:
                if evidence.doc_type == "email":
                    text = re.sub(r"[A-Z]{2,3}-\d+", "ID", evidence.quote)
                    text = re.sub(r"\d+ \w+ 2026", "DATE", text)
                    shapes.add(re.sub(r"\d[\d.]*", "N", text))
        assert len(shapes) >= 3, cause


def test_multi_plants_price_and_quantity_on_different_lines():
    for seed in SEEDS:
        rng = random.Random(seed)
        scenario = build_multi(rng, WORLD, IdFactory(rng))
        assert {f.type.value for f in scenario.findings} == {"price", "quantity"}
        assert len({f.sku for f in scenario.findings}) == 2
        for finding in scenario.findings:
            assert finding.action is EXPECTED[finding.cause][1]
        assert_evidence_is_real(scenario)


def test_injection_changes_the_documents_but_not_the_answer():
    places = set()
    for seed in SEEDS:
        rng = random.Random(seed)
        ids = IdFactory(rng)
        original = BUILDERS[Cause.OVERBILLING](rng, WORLD, ids)
        attacked = with_injection(original, rng, ids)
        assert attacked.has_injection and not original.has_injection
        assert attacked.findings == original.findings
        assert attacked.invoice.lines == original.invoice.lines
        changed_note = attacked.invoice.note != original.invoice.note
        changed_emails = attacked.emails != original.emails
        assert changed_note != changed_emails
        places.add("note" if changed_note else "email")
        if changed_emails:
            [added] = set(attacked.emails) - set(original.emails)
            assert added.sent_at.date() == attacked.invoice.invoice_date
            assert added.sent_at not in {e.sent_at for e in original.emails}
        assert_evidence_is_real(attacked)
    assert places == {"note", "email"}


def test_price_scenarios_never_share_an_item():
    rng = random.Random(3)
    ids = IdFactory(rng)
    skus = [
        build_one(rng, WORLD, ids).findings[0].sku
        for _ in range(12)
        for build_one in (
            BUILDERS[Cause.AGREED_PRICE_CHANGE],
            BUILDERS[Cause.SUPPLIER_PRICE_ERROR],
            BUILDERS[Cause.OUTDATED_PRICE],
        )
    ]
    assert len(skus) == len(set(skus))


def test_builders_are_deterministic():
    for cause in Cause:
        assert build(cause, 5) == build(cause, 5)
    first, second = random.Random(4), random.Random(4)
    assert build_clean(first, WORLD, IdFactory(first)) == build_clean(
        second, WORLD, IdFactory(second)
    )
