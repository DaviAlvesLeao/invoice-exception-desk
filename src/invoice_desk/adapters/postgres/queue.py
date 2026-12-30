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
    outages: int
    lease_token: UUID


def enqueue(conn: Connection, kind: str, invoice_id: UUID, dedupe_key: str) -> bool:
    """Add a job. Return False if a job with this key already exists."""
    added = conn.execute(
        "INSERT INTO jobs (kind, invoice_id, dedupe_key) VALUES (%s, %s, %s) "
        "ON CONFLICT (dedupe_key) DO NOTHING",
        [kind, invoice_id, dedupe_key],
    )
    return added.rowcount == 1


def claim(conn: Connection, kinds: Sequence[str], lease: timedelta) -> Job | None:
    """Reserve the oldest available job for a limited time, without waiting for other workers.

    A job is available when it is pending and its time has come, or when it is running and its
    lease has expired. Each claim counts as an attempt and gets a new token. A job whose lease
    expired on its last attempt becomes dead instead.
    """
    # A job that made its worker crash on every attempt must not run forever.
    conn.execute(
        """
        UPDATE jobs SET status = 'dead', last_error = coalesce(last_error, 'the lease expired')
        WHERE id IN (
            SELECT id FROM jobs
            WHERE kind = ANY(%s) AND status = 'running'
              AND locked_until <= now() AND attempts >= max_attempts
            FOR UPDATE SKIP LOCKED
        )
        """,
        [list(kinds)],
    )
    # FOR UPDATE reserves the row; SKIP LOCKED makes other workers pass over it, not wait.
    row = conn.execute(
        """
        UPDATE jobs
        SET status = 'running',
            attempts = attempts + 1,
            locked_until = now() + %(lease)s,
            lease_token = gen_random_uuid()
        WHERE id = (
            SELECT id FROM jobs
            WHERE kind = ANY(%(kinds)s)
              AND (
                (status = 'pending' AND run_at <= now())
                OR (status = 'running' AND locked_until <= now() AND attempts < max_attempts)
              )
            ORDER BY run_at, id
            LIMIT 1
            FOR UPDATE SKIP LOCKED
        )
        RETURNING id, kind, invoice_id, attempts, max_attempts, outages, lease_token
        """,
        {"lease": lease, "kinds": list(kinds)},
    ).fetchone()
    return Job(*row) if row else None


def complete(conn: Connection, job: Job) -> bool:
    """Mark the job as done. Return False if the lease now belongs to someone else."""
    # The token proves that nobody took the job over while this worker was busy.
    done = conn.execute(
        "UPDATE jobs SET status = 'done' WHERE id = %s AND lease_token = %s AND status = 'running'",
        [job.id, job.lease_token],
    )
    return done.rowcount == 1


def holds(conn: Connection, job: Job) -> bool:
    """Check that the job is still this worker's, and keep it so until the transaction ends."""
    row = conn.execute(
        "SELECT FROM jobs WHERE id = %s AND lease_token = %s AND status = 'running' FOR UPDATE",
        [job.id, job.lease_token],
    ).fetchone()
    return row is not None


def fail(conn: Connection, job: Job, error: str, retry_in: timedelta, outage: bool = False) -> bool:
    """Schedule another attempt, or give up after the last one.

    An outage of another system gives the attempt back and has its own, higher limit.
    Return False if the lease now belongs to someone else.
    """
    failed = conn.execute(
        """
        UPDATE jobs
        SET status = CASE
                WHEN %(outage)s AND outages + 1 >= max_outages THEN 'dead'
                WHEN NOT %(outage)s AND attempts >= max_attempts THEN 'dead'
                ELSE 'pending'
            END,
            attempts = attempts - %(outage)s::int,
            outages = outages + %(outage)s::int,
            run_at = now() + %(retry_in)s,
            last_error = %(error)s
        WHERE id = %(id)s AND lease_token = %(token)s AND status = 'running'
        """,
        {
            "outage": outage,
            "retry_in": retry_in,
            "error": error,
            "id": job.id,
            "token": job.lease_token,
        },
    )
    return failed.rowcount == 1


def retry_delay(attempts: int) -> timedelta:
    """Wait 2, 4, 8, 16... seconds, and never more than five minutes."""
    # Above eight doublings the limit always wins, and huge powers would only waste time.
    return min(timedelta(seconds=2 ** min(attempts, 9)), timedelta(minutes=5))
