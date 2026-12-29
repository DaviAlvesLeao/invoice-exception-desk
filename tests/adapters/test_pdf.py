import io

import pytest
from pypdf import PdfReader, PdfWriter

from datagen.dataset import build_dataset
from datagen.pdf import layout_for, render_invoice
from invoice_desk.adapters.pdf import UnreadablePdf, read_text


@pytest.fixture(scope="module")
def pdf():
    _, keys = build_dataset()
    return render_invoice(keys[0].invoice, layout_for("SUP-01"))


def test_text_of_a_real_invoice(pdf):
    text = read_text(pdf)
    assert "Northgate Supply Co." in text


def blank():
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    return _bytes(writer)


def _bytes(writer):
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize("content", [b"", b"not a pdf", b"%PDF-1.7 broken", blank()])
def test_files_without_readable_text_are_refused(content):
    with pytest.raises(UnreadablePdf):
        read_text(content)


def test_a_locked_file_is_refused(pdf):
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf)))
    writer.encrypt("secret", algorithm="RC4-128")
    with pytest.raises(UnreadablePdf, match="password"):
        read_text(_bytes(writer))


def test_a_very_long_file_is_refused():
    writer = PdfWriter()
    for _ in range(21):
        writer.add_blank_page(100, 100)
    with pytest.raises(UnreadablePdf, match="pages"):
        read_text(_bytes(writer))
