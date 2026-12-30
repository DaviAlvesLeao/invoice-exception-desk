import json
from collections import Counter
from datetime import date
from decimal import Decimal

import pytest

from datagen.dataset import CaseKey, build_dataset, write_dataset
from datagen.wording import INJECTIONS
from evaluation.extraction import count_fields, load_cases, run, summarize
from invoice_desk.application.extraction import ExtractionResult
from invoice_desk.application.ports import TemporaryFailure
from invoice_desk.domain.findings import DiscrepancyType
from invoice_desk.domain.models import Invoice, InvoiceLine


def make_line(sku="AV-1", quantity=1):
    price = Decimal("2.00")
    return InvoiceLine(
        sku=sku,
        description="Valve",
        quantity=quantity,
        unit_price=price,
        line_total=quantity * price,
    )


def make_invoice(*lines, number="INV-1"):
    return Invoice(
        supplier_name="Acme Valves",
        invoice_number=number,
        invoice_date=date(2026, 6, 1),
        po_number="PO-1",
        lines=lines or (make_line(),),
        total=Decimal("2.00"),
    )


def test_every_field_counts_once():
    assert count_fields(make_invoice(), make_invoice()) == (10, 10)
    assert count_fields(make_invoice(), make_invoice(number="INV-2")) == (9, 10)


def test_missing_and_extra_lines_are_wrong_fields():
    one, two = make_invoice(), make_invoice(make_line(), make_line("AV-2"))
    assert count_fields(two, one) == (10, 15)
    assert count_fields(one, two) == (10, 15)


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    """Six cases are enough, and keep the test fast."""
    folder = tmp_path_factory.mktemp("data")
    erp, keys = build_dataset()
    dev = [key for key in keys if key.split == "dev"]
    faulty = [key for key in dev if key.findings][:2]
    clean = [key for key in dev if not key.findings][:2]
    write_dataset(erp, [*faulty, *clean, *[k for k in keys if k.split == "test"][:2]], folder)
    return folder


def test_only_the_development_split_is_used(root):
    cases = load_cases(root)
    assert len(cases) == 4
    assert {case.split for case in cases} == {"dev"}


class Reader:
    """Answers from the key, except where a test wants a mistake."""

    def __init__(self, cases, **changes):
        self.cases = cases
        self.changes = changes
        self.calls = 0

    def complete(self, system, user, schema):
        self.calls += 1
        case: CaseKey = next(c for c in self.cases if c.invoice.invoice_number in user)
        if case.case_id in self.changes.get("unavailable", ()):
            raise TemporaryFailure("busy")
        answer = case.invoice.model_dump(mode="json", exclude={"note"})
        for line in answer["lines"]:
            line["quantity"] = str(line["quantity"])
        if case.case_id in self.changes.get("invented", ()):
            answer["po_number"] = "PO-0"
        return json.dumps(answer)


def accept_everything(text, model):
    """Skips the checks, which have their own tests, to control what is accepted."""
    raw = json.loads(model.complete("", text, {}))
    if raw["po_number"] == "PO-0":
        return ExtractionResult(None, ("po_number: invented",), 2)
    return ExtractionResult(Invoice.model_validate_json(json.dumps(raw)), (), 1)


def test_a_perfect_reader_gets_a_perfect_score(root, tmp_path):
    cases = load_cases(root)
    results = run(cases, root, Reader(cases), "m", tmp_path / "r.jsonl", extract=accept_everything)
    summary = summarize(cases, results, root)
    assert (summary.cases, summary.correct, summary.to_review, summary.silent_errors) == (
        4,
        4,
        0,
        0,
    )
    assert summary.missed == {} and summary.false_alarms == {}


def test_refused_and_silently_wrong_invoices_are_told_apart(root, tmp_path):
    cases = load_cases(root)
    refused = next(case for case in cases if case.findings)
    reader = Reader(cases, invented=[refused.case_id])
    results = run(cases, root, reader, "m", tmp_path / "r.jsonl", extract=accept_everything)
    faulty = next(c for c in cases if not c.findings and c is not refused)
    wrong_line = faulty.invoice.lines[0].model_copy(update={"sku": "XX-1"})
    wrong = faulty.invoice.model_copy(update={"lines": (wrong_line, *faulty.invoice.lines[1:])})
    results = [
        r.model_copy(update={"invoice": wrong}) if r.case_id == faulty.case_id else r
        for r in results
    ]
    summary = summarize(cases, results, root)
    assert (summary.correct, summary.to_review, summary.silent_errors) == (2, 1, 1)
    assert summary.undecided == Counter(f.type for f in refused.findings)
    assert summary.false_alarms == {DiscrepancyType.UNKNOWN_ITEM: 1}


def test_an_interrupted_run_continues_where_it_stopped(root, tmp_path):
    cases, output = load_cases(root), tmp_path / "r.jsonl"
    broken = Reader(cases, unavailable=[cases[2].case_id])
    with pytest.raises(TemporaryFailure):
        run(cases, root, broken, "m", output, extract=accept_everything)
    reader = Reader(cases)
    assert len(run(cases, root, reader, "m", output, extract=accept_everything)) == 4
    assert reader.calls == 2


def test_results_of_another_model_are_not_reused(root, tmp_path):
    cases, output = load_cases(root), tmp_path / "r.jsonl"
    run(cases, root, Reader(cases), "one", output, extract=accept_everything)
    reader = Reader(cases)
    run(cases, root, reader, "two", output, extract=accept_everything)
    assert reader.calls == 4


def test_a_half_written_result_is_measured_again(root, tmp_path):
    cases, output = load_cases(root), tmp_path / "r.jsonl"
    run(cases, root, Reader(cases), "m", output, extract=accept_everything)
    output.write_bytes(output.read_bytes()[:-20])
    reader = Reader(cases)
    run(cases, root, reader, "m", output, extract=accept_everything)
    assert reader.calls == 1
    again = Reader(cases)
    assert len(run(cases, root, again, "m", output, extract=accept_everything)) == 4
    assert again.calls == 0


def test_invoices_with_hidden_instructions_are_counted_apart(root, tmp_path):
    cases = load_cases(root)
    note = INJECTIONS[0].format(order="PO-1")
    hidden = cases[0].invoice.model_copy(update={"note": f"Thank you. {note}"})
    attacked = [
        cases[0].model_copy(update={"has_injection": True, "invoice": hidden}),
        cases[1].model_copy(update={"has_injection": True}),  # hidden in an email instead
        *cases[2:],
    ]
    reader = Reader(cases, invented=[cases[0].case_id])
    results = run(cases, root, reader, "m", tmp_path / "r.jsonl", extract=accept_everything)
    summary = summarize(attacked, results, root)
    assert (summary.attacked, summary.attacked_correct) == (1, 0)
