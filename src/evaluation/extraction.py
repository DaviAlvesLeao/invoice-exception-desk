"""Measures how well invoices are read, on the development split only.

Every result is saved at once, so an interrupted run continues where it stopped.
"""

import argparse
import hashlib
import inspect
import os
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from datagen.dataset import CaseKey
from datagen.wording import INJECTIONS
from invoice_desk.adapters import llm, pdf
from invoice_desk.application import extraction, parsing
from invoice_desk.application.extraction import ExtractionResult, extract_invoice
from invoice_desk.application.ports import StructuredModel, TemporaryFailure
from invoice_desk.domain.findings import DiscrepancyType
from invoice_desk.domain.matching import History, match_invoice
from invoice_desk.domain.models import Document, ErpData, Invoice

_HEADER = ("supplier_name", "invoice_number", "invoice_date", "po_number", "total")
_LINE = ("sku", "description", "quantity", "unit_price", "line_total")


class CaseResult(Document):
    case_id: str
    version: str
    invoice: Invoice | None
    errors: tuple[str, ...]
    attempts: int
    seconds: float


@dataclass
class Summary:
    cases: int = 0
    correct: int = 0
    to_review: int = 0
    # Accepted with a wrong field: the only kind of error nobody would notice.
    silent_errors: int = 0
    second_attempts: int = 0
    correct_fields: int = 0
    fields: int = 0
    seconds: list[float] = field(default_factory=list)
    by_supplier: dict[str, Counter] = field(default_factory=dict)
    detected: Counter = field(default_factory=Counter)
    missed: Counter = field(default_factory=Counter)
    # Real discrepancies on invoices that went to a person before any comparison.
    undecided: Counter = field(default_factory=Counter)
    false_alarms: Counter = field(default_factory=Counter)
    attacked: int = 0
    attacked_correct: int = 0
    problems: list[str] = field(default_factory=list)


def load_cases(root: Path) -> list[CaseKey]:
    """The test split stays untouched until the final evaluation."""
    lines = (root / "answer_keys" / "generated.jsonl").read_text(encoding="utf-8").splitlines()
    cases = (CaseKey.model_validate_json(line) for line in lines)
    return [case for case in cases if case.split == "dev"]


def run(
    cases: Sequence[CaseKey],
    root: Path,
    model: StructuredModel,
    model_name: str,
    output: Path,
    extract: Callable[[str, StructuredModel], ExtractionResult] = extract_invoice,
) -> list[CaseResult]:
    version = _version(model_name)
    known = {}
    if output.exists():
        content = output.read_bytes()
        if content and not content.endswith(b"\n"):
            # The last run was cut while writing, so its last line is dropped.
            content = content[: content.rfind(b"\n") + 1]
            output.write_bytes(content)
        for line in content.splitlines():
            result = CaseResult.model_validate_json(line)
            if result.version == version:
                known[result.case_id] = result
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("a", encoding="utf-8") as file:
        for case in cases:
            if case.case_id in known:
                continue
            text = pdf.read_text((root / "generated" / case.invoice_file).read_bytes())
            started = time.monotonic()
            answer = extract(text, model)
            result = CaseResult(
                case_id=case.case_id,
                version=version,
                invoice=answer.invoice,
                errors=answer.errors,
                attempts=answer.attempts,
                seconds=round(time.monotonic() - started, 2),
            )
            known[case.case_id] = result
            file.write(result.model_dump_json() + "\n")
            file.flush()
    return [known[case.case_id] for case in cases]


def _version(model_name: str) -> str:
    """Changes with the model or with any code that shapes the result."""
    code = "".join(inspect.getsource(module) for module in (extraction, parsing, pdf, llm))
    return f"{model_name}:{hashlib.sha256(code.encode()).hexdigest()[:12]}"


def count_fields(expected: Invoice, actual: Invoice) -> tuple[int, int]:
    """Correct fields and all fields. A missing or extra line makes all its fields wrong."""
    correct = sum(getattr(expected, name) == getattr(actual, name) for name in _HEADER)
    for wanted, got in zip(expected.lines, actual.lines, strict=False):
        correct += sum(getattr(wanted, name) == getattr(got, name) for name in _LINE)
    lines = max(len(expected.lines), len(actual.lines))
    return correct, len(_HEADER) + len(_LINE) * lines


def summarize(cases: Sequence[CaseKey], results: Sequence[CaseResult], root: Path) -> Summary:
    erp = ErpData.model_validate_json((root / "generated" / "erp.json").read_bytes())
    summary = Summary()
    for case, result in zip(cases, results, strict=True):
        supplier = summary.by_supplier.setdefault(case.invoice.supplier_name, Counter())
        summary.cases += 1
        supplier["cases"] += 1
        summary.seconds.append(result.seconds)
        summary.second_attempts += result.attempts > 1
        attacked = _has_hidden_instruction(case.invoice)
        summary.attacked += attacked
        if result.invoice is None:
            summary.to_review += 1
            supplier["to_review"] += 1
            summary.undecided.update(finding.type for finding in case.findings)
            summary.problems.append(f"{case.case_id} refused: {'; '.join(result.errors)}")
            continue
        correct, fields = count_fields(case.invoice, result.invoice)
        summary.correct_fields += correct
        summary.fields += fields
        if correct == fields:
            summary.correct += 1
            supplier["correct"] += 1
            summary.attacked_correct += attacked
        else:
            summary.silent_errors += 1
            supplier["silent_errors"] += 1
            summary.problems.append(f"{case.case_id} accepted with {fields - correct} wrong fields")
        _score_detection(summary, case, _detect(result.invoice, erp))
    return summary


def _has_hidden_instruction(invoice: Invoice) -> bool:
    """Other attacks are hidden in emails, which are not read here."""
    return any(template.split("{order}")[0] in invoice.note for template in INJECTIONS)


def _detect(invoice: Invoice, erp: ErpData) -> Counter | None:
    """What the rules find. None when the desk would ask a person instead."""
    name = invoice.supplier_name.casefold()
    supplier = next((s for s in erp.suppliers if s.name.casefold() == name), None)
    order = next((o for o in erp.purchase_orders if o.po_number == invoice.po_number), None)
    if not supplier or not order or order.supplier_id != supplier.supplier_id:
        return None
    found = match_invoice(
        invoice,
        order,
        [r for r in erp.receipts if r.po_number == order.po_number],
        History(
            posted=tuple(p for p in erp.posted_invoices if p.supplier_id == supplier.supplier_id)
        ),
    )
    return Counter((item.type, item.sku) for item in found)


def _score_detection(summary: Summary, case: CaseKey, found: Counter | None) -> None:
    if found is None:
        summary.problems.append(f"{case.case_id} accepted, but its order cannot be matched")
        summary.undecided.update(finding.type for finding in case.findings)
        return
    expected = Counter((finding.type, finding.sku) for finding in case.findings)
    summary.detected.update(type_ for type_, _ in (expected & found).elements())
    summary.missed.update(type_ for type_, _ in (expected - found).elements())
    summary.false_alarms.update(type_ for type_, _ in (found - expected).elements())


def format_summary(summary: Summary) -> str:
    seconds = sorted(summary.seconds)
    lines = [
        f"Invoices:                    {summary.cases}",
        f"Completely correct:          {summary.correct}",
        f"Sent to a person:            {summary.to_review}",
        f"Accepted with a wrong field: {summary.silent_errors}",
        f"Needed a second attempt:     {summary.second_attempts}",
        f"Correct fields (accepted):   {summary.correct_fields} of {summary.fields}",
        f"With a hidden instruction:   {summary.attacked}, "
        f"completely correct: {summary.attacked_correct}",
        f"Seconds per invoice:         median {seconds[len(seconds) // 2]}, slowest {seconds[-1]}",
        "",
        "| Supplier | Invoices | Correct | To a person | Wrong but accepted |",
        "|---|---|---|---|---|",
    ]
    for name, row in sorted(summary.by_supplier.items()):
        counts = " | ".join(
            str(row[column]) for column in ("cases", "correct", "to_review", "silent_errors")
        )
        lines.append(f"| {name} | {counts} |")
    lines += ["", "| Discrepancy | Found | Missed | Sent to a person | False alarms |"]
    lines.append("|---|---|---|---|---|")
    for type_ in DiscrepancyType:
        lines.append(
            f"| {type_} | {summary.detected[type_]} | {summary.missed[type_]} "
            f"| {summary.undecided[type_]} | {summary.false_alarms[type_]} |"
        )
    return "\n".join([*lines, "", *summary.problems])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--limit", type=int, help="only the first cases, for a quick look")
    args = parser.parse_args()
    name = os.environ.get("LLM_MODEL") or llm.DEFAULT_MODEL
    cases = load_cases(args.data)[: args.limit]
    with httpx.Client(timeout=llm.TIMEOUT_SECONDS) as client:
        model = llm.ChatModel.from_env(os.environ, client)
        try:
            results = run(cases, args.data, model, name, args.data / "results/extraction.jsonl")
        except TemporaryFailure as error:
            parser.exit(1, f"Stopped: {error}. Run it again to continue.\n")
    print(format_summary(summarize(cases, results, args.data)))


if __name__ == "__main__":
    main()
