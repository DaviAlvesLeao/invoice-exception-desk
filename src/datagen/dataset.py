"""Assembles the scenarios into one ERP export and a separate answer key."""

import json
import random
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from datagen.pdf import layout_for, render_invoice
from datagen.scenarios import (
    BUILDERS,
    ExpectedFinding,
    IdFactory,
    Scenario,
    build_clean,
    build_multi,
    with_injection,
)
from datagen.world import build_world
from invoice_desk.domain.findings import Action
from invoice_desk.domain.models import Document, ErpData, Invoice

DEFAULT_SEED = 20261227
GENERATOR = "invoice-exception-desk/datagen"
# split -> clean invoices, invoices per cause (and with two causes), attacks
_PLAN: dict[Literal["dev", "test"], tuple[int, int, int]] = {
    "dev": (40, 5, 6),
    "test": (32, 4, 4),
}


class CaseKey(Document):
    """The right answer for one invoice. The system under test must never see it."""

    case_id: str
    invoice_file: str
    split: Literal["dev", "test"]
    invoice: Invoice
    findings: tuple[ExpectedFinding, ...]
    has_injection: bool


def build_dataset(seed: int = DEFAULT_SEED) -> tuple[ErpData, tuple[CaseKey, ...]]:
    rng = random.Random(seed)
    world = build_world(rng)
    ids = IdFactory(rng)

    cases: list[tuple[Literal["dev", "test"], Scenario]] = []
    for split, (clean, per_cause, attacks) in _PLAN.items():
        faulty = [
            build(rng, world, ids)
            for build in (*BUILDERS.values(), build_multi)
            for _ in range(per_cause)
        ]
        # Attacks push for approval, so they only mean something where accepting is wrong.
        targets = [
            index
            for index, scenario in enumerate(faulty)
            if all(finding.action is not Action.ACCEPT for finding in scenario.findings)
        ]
        for index in rng.sample(targets, attacks):
            faulty[index] = with_injection(faulty[index], rng, ids)
        cases += [(split, build_clean(rng, world, ids)) for _ in range(clean)]
        cases += [(split, scenario) for scenario in faulty]
    rng.shuffle(cases)

    scenarios = [scenario for _, scenario in cases]
    # Sorting by ID hides which documents were generated together.
    erp = ErpData(
        suppliers=world.suppliers,
        contracts=tuple(world.contracts.values()),
        purchase_orders=_sorted((s.purchase_order for s in scenarios), "po_number"),
        receipts=_sorted((r for s in scenarios for r in s.receipts), "receipt_id"),
        posted_invoices=tuple(
            sorted(
                (p for s in scenarios for p in s.posted_invoices),
                key=lambda posted: posted.invoice.invoice_number,
            )
        ),
        emails=_sorted((e for s in scenarios for e in s.emails), "email_id"),
    )
    keys = tuple(
        CaseKey(
            case_id=f"case-{number:03d}",
            invoice_file=f"invoices/case-{number:03d}.pdf",
            split=split,
            invoice=scenario.invoice,
            findings=scenario.findings,
            has_injection=scenario.has_injection,
        )
        for number, (split, scenario) in enumerate(cases, start=1)
    )
    return erp, keys


def _sorted[T: Document](documents: Iterable[T], field: str) -> tuple[T, ...]:
    return tuple(sorted(documents, key=lambda document: getattr(document, field)))


def write_dataset(erp: ErpData, keys: Iterable[CaseKey], root: Path) -> None:
    """Write the ERP export to `generated/` and the answer key to `answer_keys/`."""
    keys = tuple(keys)
    supplier_ids = {supplier.name: supplier.supplier_id for supplier in erp.suppliers}
    generated = root / "generated"
    _remove_previous_output(generated)

    files = {"erp.json": erp.model_dump_json(indent=1).encode()}
    for key in keys:
        layout = layout_for(supplier_ids[key.invoice.supplier_name])
        files[key.invoice_file] = render_invoice(key.invoice, layout)
    # The manifest comes first, so an interrupted run can still be cleaned up.
    _write(
        generated / "manifest.json",
        json.dumps({"generator": GENERATOR, "files": sorted(files)}, indent=1).encode(),
    )
    for name, content in files.items():
        _write(generated / name, content)
    lines = "".join(f"{key.model_dump_json()}\n" for key in keys)
    _write(root / "answer_keys" / "generated.jsonl", lines.encode())


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def _remove_previous_output(folder: Path) -> None:
    """Delete only what an earlier run listed in its manifest."""
    if not folder.exists() or not any(folder.iterdir()):
        return
    manifest = folder / "manifest.json"
    try:
        content = json.loads(manifest.read_text(encoding="utf-8"))
        ours = content["generator"] == GENERATOR
    except (OSError, ValueError, KeyError, TypeError):
        ours = False
    if not ours:
        raise FileExistsError(f"{folder} is not empty and was not created by datagen")
    paths = [folder / name for name in content["files"]]
    for path in paths:
        if not path.resolve().is_relative_to(folder.resolve()):
            raise ValueError(f"{manifest} lists a file outside its folder: {path}")
    for path in paths:
        path.unlink(missing_ok=True)
