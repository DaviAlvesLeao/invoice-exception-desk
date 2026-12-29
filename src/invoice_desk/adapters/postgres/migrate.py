"""Creates the tables."""

from importlib.resources import files

from psycopg import Connection

_MIGRATION_LOCK = 20261228


def apply_schema(conn: Connection) -> None:
    """Does not commit. The lock stops two processes from creating the tables together."""
    conn.execute("SELECT pg_advisory_xact_lock(%s)", [_MIGRATION_LOCK])
    conn.execute(files(__package__).joinpath("schema.sql").read_bytes())
