"""Reads the text layer of a PDF."""

import io

from pypdf import PdfReader

MAX_PAGES = 20


class UnreadablePdf(ValueError):
    pass


def read_text(pdf: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(pdf))
        locked = reader.is_encrypted
        pages = 0 if locked else len(reader.pages)
        text = ""
        if pages <= MAX_PAGES and not locked:
            text = "\n".join(page.extract_text() for page in reader.pages)
    except Exception as error:  # a broken file can raise almost anything inside the parser
        raise UnreadablePdf(f"the PDF is damaged ({type(error).__name__})") from error
    if locked:
        raise UnreadablePdf("the PDF needs a password")
    if pages > MAX_PAGES:
        raise UnreadablePdf(f"the PDF has {pages} pages, more than the {MAX_PAGES} allowed")
    if not text.strip():
        raise UnreadablePdf("the PDF has no text, so it may be a scan")
    return text
