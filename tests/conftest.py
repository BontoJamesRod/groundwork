import os
import uuid

import pytest

from groundwork import db
from groundwork.chaos import _settings
from groundwork.connectors import connect
from groundwork.intake import accept
from groundwork.simulator import Simulator
from groundwork.worker import Worker


@pytest.fixture(scope="session")
def url():
    return os.environ.get("DATABASE_URL") or db.embedded_url()


@pytest.fixture
def pool(url):
    schema = f"gw_test_{uuid.uuid4().hex[:8]}"
    db.fresh_schema(url, schema)
    p = db.open_pool(url, 6, schema)
    db.migrate(p)
    yield p
    p.close()
    import psycopg
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(f'drop schema "{schema}" cascade')


class Kit:
    """A pool, a simulator and a worker, with shortcuts for the common steps."""

    def __init__(self, pool):
        self.pool, self.sim = pool, Simulator()
        self.conn = connect(_settings(), self.sim.transport())
        self.worker = Worker(pool, self.conn, base_delay=0.01, lease=30)
        self.n = 0

    def q(self, sql, *args):
        with self.pool.connection() as c:
            cur = c.execute(sql, args)
            return cur.fetchall() if cur.description else cur.rowcount

    def enquiry(self, name="Ana Reid", email="ana@example.com", phone="0491 570 156",
                message="We want to build a new home on our block.", consent=False, id=None, run=True):
        self.n += 1
        r = accept(self.pool, "web", {"id": id or f"e{self.n}", "type": "enquiry.received", "data": {
            "name": name, "email": email, "phone": phone, "message": message, "consent_share": consent}})
        if run:
            self.worker.drain()
        return r

    def milestone(self, stage, at, ref="D1", email="ana@example.com", fee=None, run=True):
        accept(self.pool, "crm", {"id": f"{ref}-{stage}", "type": "deal.milestone", "occurred_at": at,
                                  "data": {"deal_ref": ref, "email": email, "brand": "homes",
                                           "milestone": stage, "fee_cents": fee}})
        if run:
            self.worker.drain()

    def ask(self, kind):
        return self.q("select * from approvals where kind=%s and status='pending' order by created_at", kind)

    def settle(self):
        """Pretend every finished job finished a while ago, so reconcile looks at it."""
        self.q("update jobs set finished_at = finished_at - interval '1 hour' where finished_at is not null")


@pytest.fixture
def kit(pool):
    return Kit(pool)
