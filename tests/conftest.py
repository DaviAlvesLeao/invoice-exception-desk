"""Each run gets a brand-new database, dropped at the end."""

import os
import uuid

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from invoice_desk.adapters.postgres.migrate import apply_schema

SERVER = os.environ.get("DATABASE_URL", "postgresql://desk:desk@127.0.0.1:5433/desk")


@pytest.fixture(scope="session")
def database():
    try:
        admin = psycopg.connect(SERVER, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        if os.environ.get("CI"):
            raise
        pytest.skip("PostgreSQL is not running; start it with `make db`")
    name = f"desk_test_{uuid.uuid4().hex}"
    with admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        address = make_conninfo(SERVER, dbname=name)
        try:
            with psycopg.connect(address) as conn:
                apply_schema(conn)
            yield address
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def connect(database):
    """Open as many connections as a test needs, starting from empty tables."""
    opened = []

    def open_connection():
        # A test that would wait forever for a lock fails after three seconds instead.
        opened.append(psycopg.connect(database, options="-c lock_timeout=3s"))
        return opened[-1]

    yield open_connection
    for conn in opened:
        conn.close()
    with psycopg.connect(database) as conn:
        conn.execute("TRUNCATE invoices, discrepancies, jobs, outbox RESTART IDENTITY")


@pytest.fixture
def conn(connect):
    return connect()
