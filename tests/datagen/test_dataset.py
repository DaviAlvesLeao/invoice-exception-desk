import json
from collections import Counter
from itertools import pairwise

import pytest
from pypdf import PdfReader

from datagen.cli import main
from datagen.dataset import CaseKey, build_dataset, write_dataset
from invoice_desk.domain.findings import Cause
from invoice_desk.domain.models import ErpData


@pytest.fixture(scope="module")
def dataset():
    return build_dataset()


@pytest.fixture(scope="module")
def written(dataset, tmp_path_factory):
    """One shared copy on disk for tests that only read it: rendering 180 PDFs is slow."""
    root = tmp_path_factory.mktemp("written")
    write_dataset(*dataset, root)
    return root


def label(key):
    if len(key.findings) == 2:
        return "multi"
    return key.findings[0].cause if key.findings else "clean"


@pytest.mark.parametrize(
    ("split", "total", "clean", "per_cause", "attacks"),
    [("dev", 100, 40, 5, 6), ("test", 80, 32, 4, 4)],
)
def test_split_has_the_planned_counts(dataset, split, total, clean, per_cause, attacks):
    keys = [key for key in dataset[1] if key.split == split]
    counts = Counter(label(key) for key in keys)
    assert len(keys) == total
    assert counts == {"clean": clean, "multi": per_cause, **dict.fromkeys(Cause, per_cause)}
    assert sum(key.has_injection for key in keys) == attacks
    assert all(key.findings for key in keys if key.has_injection)


def test_identifiers_are_unique(dataset):
    erp, keys = dataset
    assert [key.case_id for key in keys] == [f"case-{n:03d}" for n in range(1, 181)]
    for values in (
        [po.po_number for po in erp.purchase_orders],
        [r.receipt_id for r in erp.receipts],
        [e.email_id for e in erp.emails],
        [p.invoice.invoice_number for p in erp.posted_invoices],
        [key.invoice.po_number for key in keys],
    ):
        assert len(values) == len(set(values))


def test_case_order_does_not_group_labels_or_splits(dataset):
    labels = [label(key) for key in dataset[1]]
    splits = [key.split for key in dataset[1]]
    assert sum(a == b for a, b in pairwise(labels)) < 60
    assert sum(a != b for a, b in pairwise(splits)) > 40


def test_price_emails_never_leak_between_cases(dataset):
    erp, keys = dataset
    for key in keys:
        for finding in key.findings:
            if finding.type == "price":
                priced = [e for e in erp.emails if finding.sku in e.body and "USD" in e.body]
                assert len(priced) <= 2


def test_same_seed_writes_identical_bytes(dataset, written, tmp_path):
    write_dataset(*build_dataset(), tmp_path)
    first, second = (
        {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
        for root in (written, tmp_path)
    )
    assert first == second
    assert build_dataset(seed=1)[1] != dataset[1]


def test_written_files_round_trip(dataset, written):
    erp, keys = dataset
    saved = (written / "generated/erp.json").read_text(encoding="utf-8")
    assert ErpData.model_validate_json(saved) == erp
    lines = (written / "answer_keys/generated.jsonl").read_text(encoding="utf-8").splitlines()
    assert tuple(CaseKey.model_validate_json(line) for line in lines) == keys


def test_erp_file_does_not_reveal_answers(written):
    saved = (written / "generated/erp.json").read_text(encoding="utf-8")
    assert not [cause for cause in Cause if cause.value in saved]
    assert "case-" not in saved
    assert "injection" not in saved


def test_rewriting_removes_only_files_it_created(dataset, tmp_path):
    erp, keys = dataset
    write_dataset(erp, keys, tmp_path)
    manifest = tmp_path / "generated/manifest.json"
    files = json.loads(manifest.read_text())["files"]
    stale = tmp_path / "generated/invoices/case-999.pdf"
    stale.parent.mkdir(exist_ok=True)
    stale.write_bytes(b"old")
    manifest.write_text(json.dumps({"files": [*files, "invoices/case-999.pdf"]}))
    personal = tmp_path / "generated/notes.txt"
    personal.write_text("mine")
    handmade = tmp_path / "answer_keys/handmade.jsonl"
    handmade.write_text("{}")

    write_dataset(erp, keys, tmp_path)

    assert not stale.exists()
    assert personal.read_text() == "mine"
    assert handmade.read_text() == "{}"


def test_refuses_a_folder_it_did_not_create(dataset, tmp_path):
    personal = tmp_path / "generated/notes.txt"
    personal.parent.mkdir()
    personal.write_text("mine")
    with pytest.raises(FileExistsError):
        write_dataset(*dataset, tmp_path)
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == [personal]


def test_manifest_cannot_point_outside_the_folder(dataset, tmp_path):
    outside = tmp_path / "important.txt"
    outside.write_text("keep")
    generated = tmp_path / "data/generated"
    generated.mkdir(parents=True)
    (generated / "manifest.json").write_text(json.dumps({"files": ["../../important.txt"]}))
    with pytest.raises(ValueError, match="outside"):
        write_dataset(*dataset, tmp_path / "data")
    assert outside.read_text() == "keep"


def test_command_writes_the_dataset(tmp_path, capsys):
    main(["--out", str(tmp_path / "data")])
    assert (tmp_path / "data/generated/erp.json").exists()
    assert "180 invoices" in capsys.readouterr().out


def test_command_explains_a_refused_folder(tmp_path, capsys):
    (tmp_path / "generated").mkdir()
    (tmp_path / "generated/notes.txt").write_text("mine")
    with pytest.raises(SystemExit):
        main(["--out", str(tmp_path)])
    assert "not created by datagen" in capsys.readouterr().err


def test_every_case_has_its_invoice_as_pdf(dataset, written):
    for key in dataset[1][:10]:
        reader = PdfReader(written / "generated" / key.invoice_file)
        text = "".join(page.extract_text() for page in reader.pages)
        assert key.invoice.invoice_number in text
    assert len(list((written / "generated/invoices").glob("*.pdf"))) == 180
