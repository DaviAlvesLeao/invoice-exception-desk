"""A job queue in one PostgreSQL table.

No function here commits. The caller owns the transaction, so a job can be created together
with the state change that asks for it. All times come from the database clock.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from psycopg import Connection


@dataclass(frozen=True)
class Job:
    id: int
    kind: str
    invoice_id: UUID
    attempts: int
    max_attempts: int
    lease_token: UUID


def enqueue(conn: Connection, kind: str, invoice_id: UUID, dedupe_key: str) -> bool:
    """Add a job. Return False if a job with this key already exists."""
    raise NotImplementedError


def claim(conn: Connection, kinds: Sequence[str], lease: timedelta) -> Job | None:
    """Reserve the oldest available job for a limited time, without waiting for other workers.

    A job is available when it is pending and its time has come, or when it is running and its
    lease has expired. Each claim counts as an attempt and gets a new token. A job whose lease
    expired on its last attempt becomes dead instead.
    """
    raise NotImplementedError


def complete(conn: Connection, job: Job) -> bool:
    """Mark the job as done. Return False if the lease now belongs to someone else."""
    raise NotImplementedError


def fail(conn: Connection, job: Job, error: str, retry_in: timedelta) -> bool:
    """Schedule another attempt, or give up after the last one.

    Return False if the lease now belongs to someone else.
    """
    raise NotImplementedError


def retry_delay(attempts: int) -> timedelta:
    """Wait 2, 4, 8, 16... seconds, and never more than five minutes."""
    raise NotImplementedError
