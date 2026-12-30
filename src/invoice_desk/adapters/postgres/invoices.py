"""Stores invoices, what was found on them and the events they cause.

No function here commits: the caller decides what belongs to one transaction.
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb

from invoice_desk.domain.matching import Discrepancy
from invoice_desk.domain.models import Invoice
from invoice_desk.domain.states import InvoiceState, ReviewReason, advance


@dataclass(frozen=True)
class StoredInvoice:
    invoice_id: UUID
    state: InvoiceState
    review_reason: ReviewReason | None
    errors: tuple[str, ...]
    invoice: Invoice | None
    supplier_id: str | None
    discrepancies: tuple[Discrepancy, ...]


def add_invoice(conn: Connection, pdf: bytes) -> tuple[UUID, bool]:
    """Return the invoice ID and whether it is new. The same file is stored only once."""
    digest = hashlib.sha256(pdf).hexdigest()
    row = conn.execute(
        "INSERT INTO invoices (file_sha256, pdf) VALUES (%s, %s) "
        "ON CONFLICT (file_sha256) DO NOTHING RETURNING id",
        [digest, pdf],
    ).fetchone()
    if row:
        return row[0], True
    known = conn.execute("SELECT id FROM invoices WHERE file_sha256 = %s", [digest]).fetchone()
    return known[0], False


def read_pdf(conn: Connection, invoice_id: UUID) -> bytes:
    return _one(conn, "SELECT pdf FROM invoices WHERE id = %s", invoice_id)[0]


def get_invoice(conn: Connection, invoice_id: UUID) -> StoredInvoice:
    state, reason, errors, extracted, supplier_id = _one(
        conn,
        "SELECT state, review_reason, errors, extracted, supplier_id FROM invoices WHERE id = %s",
        invoice_id,
    )
    found = conn.execute(
        "SELECT type, sku, amount_at_risk, duplicate_of FROM discrepancies "
        "WHERE invoice_id = %s ORDER BY position",
        [invoice_id],
    )
    return StoredInvoice(
        invoice_id=invoice_id,
        state=InvoiceState(state),
        review_reason=ReviewReason(reason) if reason else None,
        errors=tuple(errors),
        invoice=Invoice.model_validate(extracted) if extracted else None,
        supplier_id=supplier_id,
        discrepancies=tuple(
            Discrepancy(type=type_, sku=sku, amount_at_risk=amount, duplicate_of=duplicate_of)
            for type_, sku, amount, duplicate_of in found
        ),
    )


def change_state(
    conn: Connection,
    invoice_id: UUID,
    target: InvoiceState,
    reason: ReviewReason | None = None,
    errors: Sequence[str] = (),
) -> None:
    """Move the invoice and record the event, so both are saved or neither is."""
    (state,) = _one(conn, "SELECT state FROM invoices WHERE id = %s FOR UPDATE", invoice_id)
    current = InvoiceState(state)
    advance(current, target)
    conn.execute(
        "UPDATE invoices SET state = %s, review_reason = %s, errors = %s, updated_at = now() "
        "WHERE id = %s",
        [target, reason, Jsonb(list(errors)), invoice_id],
    )
    conn.execute(
        "INSERT INTO outbox (event_type, invoice_id, payload) VALUES (%s, %s, %s)",
        [f"invoice.{target}", invoice_id, Jsonb({"from": current, "reason": reason})],
    )


def save_extraction(conn: Connection, invoice_id: UUID, invoice: Invoice) -> None:
    conn.execute(
        "UPDATE invoices SET extracted = %s, updated_at = now() WHERE id = %s",
        [Jsonb(invoice.model_dump(mode="json")), invoice_id],
    )


def lock_supplier(conn: Connection, supplier_id: str) -> None:
    """Let one worker at a time compare this supplier, until the transaction ends."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [supplier_id])


def matched_invoices(conn: Connection, supplier_id: str, before: UUID) -> tuple[Invoice, ...]:
    """The supplier's invoices compared earlier than the given one, oldest first."""
    rows = conn.execute(
        "SELECT extracted FROM invoices "
        "WHERE supplier_id = %(supplier)s AND id <> %(id)s AND extracted IS NOT NULL "
        "AND matched_at < coalesce("
        "  (SELECT matched_at FROM invoices WHERE id = %(id)s), 'infinity') "
        "ORDER BY matched_at",
        {"supplier": supplier_id, "id": before},
    )
    return tuple(Invoice.model_validate(extracted) for (extracted,) in rows)


def replace_discrepancies(
    conn: Connection, invoice_id: UUID, supplier_id: str, found: Sequence[Discrepancy]
) -> None:
    # now() is when the transaction began, which may be before it waited for the supplier lock.
    conn.execute(
        "UPDATE invoices SET supplier_id = %s, updated_at = now(), "
        "matched_at = coalesce(matched_at, clock_timestamp()) WHERE id = %s",
        [supplier_id, invoice_id],
    )
    conn.execute("DELETE FROM discrepancies WHERE invoice_id = %s", [invoice_id])
    for position, item in enumerate(found):
        conn.execute(
            "INSERT INTO discrepancies "
            "(invoice_id, position, type, sku, amount_at_risk, duplicate_of) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            [invoice_id, position, item.type, item.sku, item.amount_at_risk, item.duplicate_of],
        )


def _one(conn: Connection, query: str, invoice_id: UUID) -> tuple:
    row = conn.execute(query, [invoice_id]).fetchone()
    if row is None:
        raise LookupError(f"there is no invoice {invoice_id}")
    return row


def list_invoices(conn: Connection, limit: int = 50) -> list[tuple[UUID, str, str | None]]:
    """ID, state and review reason of the newest invoices."""
    return conn.execute(
        "SELECT id, state, review_reason FROM invoices ORDER BY created_at DESC, id LIMIT %s",
        [limit],
    ).fetchall()


def fail_abandoned_invoices(conn: Connection) -> None:
    """Mark invoices whose last job died, so that they do not look busy forever."""
    rows = conn.execute(
        """
        SELECT id FROM invoices
        WHERE state IN ('received', 'extracting', 'matching', 'investigating')
          AND EXISTS (
            SELECT FROM jobs WHERE invoice_id = invoices.id AND status = 'dead'
          )
          AND NOT EXISTS (
            SELECT FROM jobs
            WHERE invoice_id = invoices.id AND status IN ('pending', 'running')
          )
        FOR UPDATE SKIP LOCKED
        """
    ).fetchall()
    for (invoice_id,) in rows:
        change_state(conn, invoice_id, InvoiceState.FAILED)
