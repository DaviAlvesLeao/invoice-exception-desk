"""Takes jobs from the queue and moves invoices forward.

Every job has three parts. A short transaction reserves it and loads what it needs. The slow
work, such as calling the ERP or the model, runs with no transaction open. A last transaction
saves the result, the new state, the next job and the event together, or none of them.
"""

import logging
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol
from uuid import UUID

from psycopg import Connection, OperationalError

from invoice_desk.adapters.pdf import UnreadablePdf, read_text
from invoice_desk.adapters.postgres.invoices import (
    add_invoice,
    change_state,
    fail_abandoned_invoices,
    get_invoice,
    lock_supplier,
    matched_invoices,
    read_pdf,
    replace_discrepancies,
    save_extraction,
)
from invoice_desk.adapters.postgres.queue import (
    Job,
    claim,
    complete,
    enqueue,
    fail,
    holds,
    retry_delay,
)
from invoice_desk.application.extraction import extract_invoice
from invoice_desk.application.ports import ErpGateway, StructuredModel, TemporaryFailure
from invoice_desk.application.processing import ErpFacts, NeedsPerson, gather_facts
from invoice_desk.domain.matching import History, match_invoice
from invoice_desk.domain.models import Invoice
from invoice_desk.domain.states import InvoiceState, ReviewReason

# Longer than the slowest job: two model calls of two minutes each.
LEASE = timedelta(minutes=5)
IDLE_SECONDS = 1.0
RECONNECT_SECONDS = 5.0
log = logging.getLogger("invoice_desk.worker")


class LostLease(Exception):
    """Another worker took the job over, so this result must be thrown away."""


class Step(Protocol):
    """One kind of job. `work` gets no connection, so it cannot hold a transaction open."""

    state: InvoiceState

    def load(self, conn: Connection, invoice_id: UUID) -> Any: ...

    def work(self, loaded: Any) -> Any: ...

    def save(self, conn: Connection, job: Job, result: Any) -> None: ...


class ExtractStep:
    state = InvoiceState.EXTRACTING

    def __init__(self, model: StructuredModel) -> None:
        self._model = model

    def load(self, conn: Connection, invoice_id: UUID) -> bytes:
        return read_pdf(conn, invoice_id)

    def work(self, pdf: bytes) -> Invoice | NeedsPerson:
        try:
            text = read_text(pdf)
        except UnreadablePdf as error:
            return NeedsPerson(ReviewReason.INVALID_EXTRACTION, (str(error),))
        result = extract_invoice(text, self._model)
        return result.invoice or NeedsPerson(ReviewReason.INVALID_EXTRACTION, result.errors)

    def save(self, conn: Connection, job: Job, result: Invoice | NeedsPerson) -> None:
        if isinstance(result, NeedsPerson):
            _ask_person(conn, job, result)
            return
        save_extraction(conn, job.invoice_id, result)
        change_state(conn, job.invoice_id, InvoiceState.MATCHING)
        _enqueue_next(conn, "match", job)


@dataclass(frozen=True)
class _Compared:
    invoice: Invoice
    facts: ErpFacts


class MatchStep:
    state = InvoiceState.MATCHING

    def __init__(self, erp: ErpGateway) -> None:
        self._erp = erp

    def load(self, conn: Connection, invoice_id: UUID) -> Invoice:
        invoice = get_invoice(conn, invoice_id).invoice
        if invoice is None:
            raise ValueError("the invoice has not been extracted yet")
        return invoice

    def work(self, invoice: Invoice) -> _Compared | NeedsPerson:
        facts = gather_facts(invoice, self._erp)
        return facts if isinstance(facts, NeedsPerson) else _Compared(invoice, facts)

    def save(self, conn: Connection, job: Job, result: _Compared | NeedsPerson) -> None:
        if isinstance(result, NeedsPerson):
            _ask_person(conn, job, result)
            return
        facts = result.facts
        # Two copies compared at the same moment would not see each other without this lock.
        lock_supplier(conn, facts.supplier_id)
        history = History(
            posted=facts.posted_invoices,
            in_progress=matched_invoices(conn, facts.supplier_id, before=job.invoice_id),
        )
        found = match_invoice(result.invoice, facts.purchase_order, facts.receipts, history)
        replace_discrepancies(conn, job.invoice_id, facts.supplier_id, found)
        if found:
            change_state(conn, job.invoice_id, InvoiceState.INVESTIGATING)
            _enqueue_next(conn, "investigate", job)
        else:
            _ask_person(conn, job, NeedsPerson(ReviewReason.NO_DISCREPANCIES, ()))


def submit(conn: Connection, pdf: bytes) -> tuple[UUID, bool]:
    """Store the invoice and ask for its extraction. Does not commit."""
    invoice_id, created = add_invoice(conn, pdf)
    if created:
        enqueue(conn, "extract", invoice_id, f"extract:{invoice_id}:submitted")
    return invoice_id, created


def retry(conn: Connection, invoice_id: UUID) -> bool:
    """Give a failed invoice a new round. Does not commit. Return False if it is not needed."""
    stored = get_invoice(conn, invoice_id)
    if stored.state is not InvoiceState.FAILED:
        return False
    # What was already read is kept, so only the comparison has to be repeated.
    kind = "match" if stored.invoice else "extract"
    (dead,) = conn.execute(
        "SELECT count(*) FROM jobs WHERE invoice_id = %s AND status = 'dead'", [invoice_id]
    ).fetchone()
    return enqueue(conn, kind, invoice_id, f"{kind}:{invoice_id}:retry-{dead}")


def run_once(conn: Connection, steps: Mapping[str, Step], lease: timedelta = LEASE) -> bool:
    """Handle one job. Return False when there is nothing to do now."""
    with conn.transaction():
        job = claim(conn, list(steps), lease)
        fail_abandoned_invoices(conn)
    if job is None:
        return False
    step = steps[job.kind]
    log.info("job %s: %s invoice %s", job.id, job.kind, job.invoice_id)
    try:
        with conn.transaction():
            if not holds(conn, job):
                raise LostLease
            # After a crash the invoice is already in this state.
            if get_invoice(conn, job.invoice_id).state is not step.state:
                change_state(conn, job.invoice_id, step.state)
            loaded = step.load(conn, job.invoice_id)
        result = step.work(loaded)
        with conn.transaction():
            if not complete(conn, job):
                raise LostLease
            step.save(conn, job, result)
    except LostLease:
        log.warning("job %s: another worker took over, result discarded", job.id)
    except Exception as error:
        _give_back(conn, job, error)
    return True


def run_forever(
    connect: Callable[[], Connection],
    steps: Mapping[str, Step],
    stop: threading.Event,
    pause: float | None = None,
) -> None:
    """Work until asked to stop, and reconnect when the database goes away.

    The current job is always finished first. `pause` replaces every wait in tests.
    """
    while not stop.is_set():
        try:
            with connect() as conn:
                while not stop.is_set():
                    if not run_once(conn, steps):
                        stop.wait(pause or IDLE_SECONDS)
        except OperationalError as error:
            # An unfinished job is safe: its lease expires and it is claimed again.
            log.warning("lost the database (%s), connecting again", type(error).__name__)
            stop.wait(pause or RECONNECT_SECONDS)


def _give_back(conn: Connection, job: Job, error: Exception) -> None:
    problem = f"{type(error).__name__}: {error}"[:500]
    outage = isinstance(error, TemporaryFailure)
    if outage:
        log.warning("job %s: will try again: %s", job.id, problem)
    else:
        log.error("job %s: attempt %s hit a bug or bad data: %s", job.id, job.attempts, problem)
    wait = retry_delay(job.outages + 1 if outage else job.attempts)
    with conn.transaction():
        fail(conn, job, problem, wait, outage)
        fail_abandoned_invoices(conn)


def _ask_person(conn: Connection, job: Job, why: NeedsPerson) -> None:
    change_state(conn, job.invoice_id, InvoiceState.NEEDS_REVIEW, why.reason, why.errors)


def _enqueue_next(conn: Connection, kind: str, job: Job) -> None:
    # The key names the job that asked for it, so repeating that job cannot ask twice.
    enqueue(conn, kind, job.invoice_id, f"{kind}:{job.invoice_id}:after-{job.id}")
