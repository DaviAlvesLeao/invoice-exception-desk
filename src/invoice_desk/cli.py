"""Command line of the desk: migrate, submit, worker, show and retry."""

import argparse
import logging
import os
import signal
import threading
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID

import httpx
import psycopg

from invoice_desk.adapters import erp, llm
from invoice_desk.adapters.postgres.invoices import get_invoice, list_invoices
from invoice_desk.adapters.postgres.migrate import apply_schema
from invoice_desk.worker import ExtractStep, MatchStep, retry, run_forever, run_once, submit

DEFAULT_DATABASE_URL = "postgresql://desk:desk@127.0.0.1:5433/desk"
DEFAULT_ERP_URL = "http://127.0.0.1:8100"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="desk", description="Invoice Exception Desk.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="create the database tables")
    submit_command = commands.add_parser("submit", help="add invoices to the queue")
    submit_command.add_argument("files", nargs="+", type=Path, metavar="PDF")
    worker = commands.add_parser("worker", help="process the queue")
    worker.add_argument("--drain", action="store_true", help="stop when nothing is ready to run")
    show = commands.add_parser("show", help="list invoices, or show one")
    show.add_argument("invoice_id", nargs="?", type=UUID, metavar="ID")
    retry_command = commands.add_parser("retry", help="try a failed invoice again")
    retry_command.add_argument("invoice_id", type=UUID, metavar="ID")
    args = parser.parse_args(argv)
    address = os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL

    try:
        conn = psycopg.connect(address)
    except (psycopg.OperationalError, psycopg.ProgrammingError):
        # The original message may repeat the address, and with it a password.
        parser.error("cannot use the database; start it with `make db` or check DATABASE_URL")
    try:
        with conn:
            if args.command == "migrate":
                apply_schema(conn)
            elif args.command == "submit":
                _submit(conn, args.files)
            elif args.command == "worker":
                conn.commit()
                _work(conn, address, args.drain)
            elif args.command == "retry":
                queued = retry(conn, args.invoice_id)
                print(
                    "queued again"
                    if queued
                    else "nothing to do: this invoice has not failed, or already waits"
                )
            else:
                _show(conn, args.invoice_id)
    except (OSError, LookupError) as error:
        parser.error(str(error))
    except psycopg.errors.UndefinedTable:
        parser.error("the tables do not exist yet; run `desk migrate` first")
    except psycopg.OperationalError:
        parser.error("lost the database connection")


def _submit(conn: psycopg.Connection, files: Sequence[Path]) -> None:
    # Read everything first, so a wrong path adds nothing.
    for content in [path.read_bytes() for path in files]:
        invoice_id, created = submit(conn, content)
        print("submitted" if created else "already known:", invoice_id)


def _work(conn: psycopg.Connection, address: str, drain: bool) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    erp_url = os.environ.get("ERP_BASE_URL") or DEFAULT_ERP_URL
    with (
        httpx.Client(base_url=erp_url, timeout=erp.TIMEOUT_SECONDS) as erp_client,
        httpx.Client(timeout=llm.TIMEOUT_SECONDS) as model_client,
    ):
        steps = {
            "extract": ExtractStep(llm.ChatModel.from_env(os.environ, model_client)),
            "match": MatchStep(erp.HttpErp(erp_client)),
        }
        if drain:
            while not stop.is_set() and run_once(conn, steps):
                pass
        else:
            run_forever(lambda: psycopg.connect(address), steps, stop)


def _show(conn: psycopg.Connection, invoice_id: UUID | None) -> None:
    if invoice_id is None:
        rows = list_invoices(conn)
        for known_id, state, reason in rows:
            print(known_id, state, reason or "")
        if not rows:
            print("No invoices yet.")
        return
    stored = get_invoice(conn, invoice_id)
    print("state:", stored.state.value, f"({stored.review_reason})" if stored.review_reason else "")
    if stored.invoice:
        invoice = stored.invoice
        print(
            f"invoice: {invoice.invoice_number} from {invoice.supplier_name}, "
            f"order {invoice.po_number}, total USD {invoice.total}"
        )
    for error in stored.errors:
        print("problem:", error)
    for item in stored.discrepancies:
        subject = f"of {item.duplicate_of}" if item.duplicate_of else item.sku
        print(f"discrepancy: {item.type} {subject}, USD {item.amount_at_risk} at risk")
