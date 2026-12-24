"""A small job queue in Postgres.

Keeping the queue in the same database as the records means "save the enquiry" and
"remember to tell HubSpot" happen in one transaction: both, or neither.
"""

import uuid

import psycopg
from psycopg.types.json import Jsonb

from .connectors import Transient


class LostLease(Exception):
    """We took too long and another worker may own this job now. Undo our changes."""


class NotYet(Transient):
    """Something this depends on has not arrived. Try again later."""


def enqueue(c, kind: str, key: str, payload: dict | None = None) -> None:
    c.execute(
        """insert into jobs (kind, key, payload) values (%s,%s,%s)
           on conflict (kind, key) where status = 'queued' do nothing""",
        (kind, key, Jsonb(payload or {})))


def claim(pool, lease_seconds: float) -> dict | None:
    """Take the next ready job, including any left behind by a worker that died."""
    with pool.connection() as c:
        return c.execute(
            """update jobs set status='running', attempts=attempts+1, lease_token=%s,
                      lease_until=now() + make_interval(secs => %s)
               where id = (select id from jobs
                           where (status='queued' and run_after <= now())
                              or (status='running' and lease_until < now())
                           order by run_after, id limit 1 for update skip locked)
               returning *""", (uuid.uuid4(), lease_seconds)).fetchone()


def finish(c, job: dict) -> None:
    """Call inside the transaction that did the work."""
    done = c.execute(
        "update jobs set status='done', finished_at=now(), last_error=null "
        "where id=%s and lease_token=%s and status='running'", (job["id"], job["lease_token"]))
    if done.rowcount == 0:
        raise LostLease(job["id"])


def fail(pool, job: dict, error: Exception, base_delay: float, rng) -> str:
    """Schedule a retry, or give up and leave the job for a person. Returns the new status."""
    mine = "where id=%s and lease_token=%s and status='running'"
    ids = (job["id"], job["lease_token"])
    text = str(error)[:500]
    with pool.connection() as c:
        if not isinstance(error, Transient) or job["attempts"] >= job["max_attempts"]:
            c.execute(f"update jobs set status='dead', finished_at=now(), last_error=%s {mine}",
                      (text, *ids))
            return "dead"
        delay = min(base_delay * 2 ** (job["attempts"] - 1), 3600) * rng.uniform(0.5, 1.0)
        delay = max(delay, error.retry_after or 0)
        try:
            c.execute(f"update jobs set status='queued', last_error=%s, "
                      f"run_after=now() + make_interval(secs => %s) {mine}", (text, delay, *ids))
            return "queued"
        except psycopg.errors.UniqueViolation:
            # A newer job for the same record is already waiting and will do this work.
            c.execute(f"update jobs set status='superseded', finished_at=now(), last_error=%s {mine}",
                      (text, *ids))
            return "superseded"


def replay(c, job_id: int) -> bool:
    """Give a dead job a fresh set of attempts."""
    try:
        with c.transaction():
            return c.execute(
                "update jobs set status='queued', attempts=0, run_after=now(), finished_at=null "
                "where id=%s and status='dead'", (job_id,)).rowcount == 1
    except psycopg.errors.UniqueViolation:
        return c.execute("update jobs set status='superseded' where id=%s and status='dead'",
                         (job_id,)).rowcount == 1
