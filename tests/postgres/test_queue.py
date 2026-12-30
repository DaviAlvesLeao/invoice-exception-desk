"""The job queue, one block at a time.

Run one block with, for example: pytest tests/postgres/test_queue.py -k TestClaim -q
"""

import threading
import time
from collections import Counter
from datetime import timedelta

import pytest

from invoice_desk.adapters.postgres.invoices import add_invoice
from invoice_desk.adapters.postgres.queue import (
    claim,
    complete,
    enqueue,
    fail,
    holds,
    retry_delay,
)

LEASE = timedelta(minutes=5)
KINDS = ["extract"]


@pytest.fixture
def invoice_id(conn):
    invoice_id, _ = add_invoice(conn, b"%PDF fake")
    conn.commit()
    return invoice_id


def add_jobs(conn, invoice_id, count, kind="extract"):
    for number in range(count):
        enqueue(conn, kind, invoice_id, f"{kind}:{number}")
    conn.commit()


def row(conn, job_id, column):
    return conn.execute(f"SELECT {column} FROM jobs WHERE id = %s", [job_id]).fetchone()[0]


def expire_lease(conn, job):
    conn.execute(
        "UPDATE jobs SET locked_until = now() - interval '1 second' WHERE id = %s", [job.id]
    )
    conn.commit()


class TestEnqueue:
    def count(self, conn):
        return conn.execute("SELECT count(*) FROM jobs").fetchone()[0]

    def test_a_job_exists_for_others_only_after_the_commit(self, connect, conn, invoice_id):
        other = connect()
        assert enqueue(conn, "extract", invoice_id, "extract:1") is True
        assert self.count(other) == 0
        conn.commit()
        assert self.count(other) == 1

    def test_a_rollback_removes_the_job(self, conn, invoice_id):
        enqueue(conn, "extract", invoice_id, "extract:1")
        conn.rollback()
        assert self.count(conn) == 0

    def test_a_repeated_key_adds_nothing(self, conn, invoice_id):
        enqueue(conn, "extract", invoice_id, "extract:1")
        assert enqueue(conn, "extract", invoice_id, "extract:1") is False
        assert self.count(conn) == 1


class TestClaim:
    def test_an_empty_queue_gives_nothing(self, conn):
        assert claim(conn, KINDS, LEASE) is None

    def test_the_claimed_job_is_reserved(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 1)
        job = claim(conn, KINDS, LEASE)
        assert (job.kind, job.invoice_id, job.attempts, job.max_attempts) == (
            "extract",
            invoice_id,
            1,
            5,
        )
        assert row(conn, job.id, "status") == "running"
        assert row(conn, job.id, "lease_token") == job.lease_token
        assert row(conn, job.id, "locked_until - now()") == LEASE
        conn.commit()
        assert claim(conn, KINDS, LEASE) is None

    def test_only_the_requested_kinds_are_claimed(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 1, kind="investigate")
        assert claim(conn, ["extract", "match"], LEASE) is None
        assert claim(conn, ["match", "investigate"], LEASE).kind == "investigate"

    def test_a_job_waits_for_its_time(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 1)
        conn.execute("UPDATE jobs SET run_at = now() + interval '1 minute'")
        assert claim(conn, KINDS, LEASE) is None

    def test_the_oldest_job_goes_first(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 3)
        conn.execute(
            "UPDATE jobs SET run_at = now() - interval '1 hour' WHERE dedupe_key = 'extract:2'"
        )
        order = [row(conn, claim(conn, KINDS, LEASE).id, "dedupe_key") for _ in range(3)]
        assert order == ["extract:2", "extract:0", "extract:1"]


class TestConcurrency:
    def test_two_open_transactions_get_different_jobs(self, connect, conn, invoice_id):
        add_jobs(conn, invoice_id, 2)
        other = connect()
        assert claim(conn, KINDS, LEASE).id != claim(other, KINDS, LEASE).id

    def test_a_worker_does_not_wait_for_a_job_being_claimed(self, connect, conn, invoice_id):
        add_jobs(conn, invoice_id, 1)
        other = connect()
        other.execute("SET lock_timeout = '1s'")
        assert claim(conn, KINDS, LEASE) is not None
        assert claim(other, KINDS, LEASE) is None

    def test_many_workers_run_each_job_once(self, connect, conn, invoice_id):
        add_jobs(conn, invoice_id, 100)
        connections = [connect() for _ in range(8)]
        done, problems = Counter(), []

        def work(own):
            try:
                while job := claim(own, KINDS, LEASE):
                    own.commit()
                    done[job.id] += 1
                    assert complete(own, job)
                    own.commit()
                # Even a claim that finds nothing may hold a row lock until its transaction ends.
                own.commit()
            except Exception as error:
                problems.append(error)

        threads = [threading.Thread(target=work, args=[own]) for own in connections]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        assert not any(thread.is_alive() for thread in threads)
        assert problems == []
        assert len(done) == 100
        assert set(done.values()) == {1}


class TestLease:
    def test_a_finished_job_is_not_claimed_again(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 1)
        job = claim(conn, KINDS, LEASE)
        assert complete(conn, job) is True
        assert row(conn, job.id, "status") == "done"
        conn.commit()
        assert claim(conn, KINDS, LEASE) is None

    def test_an_abandoned_job_is_taken_over(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 1)
        first = claim(conn, KINDS, LEASE)
        expire_lease(conn, first)
        second = claim(conn, KINDS, LEASE)
        assert second.id == first.id
        assert second.attempts == 2
        assert second.lease_token != first.lease_token

    def test_the_old_worker_can_no_longer_change_the_job(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 1)
        first = claim(conn, KINDS, LEASE)
        expire_lease(conn, first)
        second = claim(conn, KINDS, LEASE)
        assert complete(conn, first) is False
        assert fail(conn, first, "late", timedelta(0)) is False
        assert row(conn, second.id, "status") == "running"
        assert complete(conn, second) is True

    def test_a_job_finishes_only_once(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 1)
        job = claim(conn, KINDS, LEASE)
        assert complete(conn, job) is True
        assert complete(conn, job) is False
        assert fail(conn, job, "late", timedelta(0)) is False


class TestOutages:
    """An outage says nothing about the job, so it must not use up its attempts."""

    def fail_with_outage(self, conn):
        job = claim(conn, KINDS, LEASE)
        assert fail(conn, job, "the ERP is down", timedelta(0), outage=True) is True
        conn.commit()
        return job

    def test_many_outages_leave_the_attempts_untouched(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 1)
        for number in range(10):
            job = self.fail_with_outage(conn)
            assert (job.attempts, job.outages) == (1, number)
        assert row(conn, job.id, "status") == "pending"

    def test_an_endless_outage_ends_the_job(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 1)
        conn.execute("UPDATE jobs SET max_outages = 2")
        self.fail_with_outage(conn)
        job = self.fail_with_outage(conn)
        assert row(conn, job.id, "status") == "dead"


class TestHolds:
    def test_only_the_current_worker_holds_the_job(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 1)
        first = claim(conn, KINDS, LEASE)
        assert holds(conn, first) is True
        expire_lease(conn, first)
        second = claim(conn, KINDS, LEASE)
        assert (holds(conn, first), holds(conn, second)) == (False, True)
        complete(conn, second)
        assert holds(conn, second) is False


class TestRetry:
    def test_the_wait_doubles_up_to_five_minutes(self):
        waits = [retry_delay(attempts).total_seconds() for attempts in (1, 2, 3, 4, 20, 5000)]
        assert waits == [2, 4, 8, 16, 300, 300]

    def test_a_failed_job_returns_after_the_wait(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 1)
        job = claim(conn, KINDS, LEASE)
        assert fail(conn, job, "the ERP is down", timedelta(seconds=0.2)) is True
        conn.commit()
        assert row(conn, job.id, "status") == "pending"
        assert row(conn, job.id, "last_error") == "the ERP is down"
        assert claim(conn, KINDS, LEASE) is None
        conn.commit()
        time.sleep(0.25)
        assert claim(conn, KINDS, LEASE).attempts == 2

    def test_the_last_failure_ends_the_job(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 1)
        conn.execute("UPDATE jobs SET max_attempts = 2")
        for _ in range(2):
            job = claim(conn, KINDS, LEASE)
            assert fail(conn, job, "still down", timedelta(0)) is True
            conn.commit()
        assert row(conn, job.id, "status") == "dead"
        assert claim(conn, KINDS, LEASE) is None

    def test_a_job_that_keeps_killing_its_worker_ends_too(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 1)
        conn.execute("UPDATE jobs SET max_attempts = 1")
        job = claim(conn, KINDS, LEASE)
        expire_lease(conn, job)
        assert claim(conn, KINDS, LEASE) is None
        assert row(conn, job.id, "status") == "dead"

    def test_a_dead_job_does_not_hide_the_next_one(self, conn, invoice_id):
        add_jobs(conn, invoice_id, 2)
        conn.execute("UPDATE jobs SET max_attempts = 1 WHERE dedupe_key = 'extract:0'")
        job = claim(conn, KINDS, LEASE)
        expire_lease(conn, job)
        other = claim(conn, KINDS, LEASE)
        assert row(conn, other.id, "dedupe_key") == "extract:1"
