"""The reliability experiment: same events, same faults, different ways of handling them.

Every run gets repeated webhooks, webhooks out of order, 429s, 503s, replies lost after the
work was done, and a worker that dies part-way. Afterwards we count what the CRM and boards
actually contain and compare that with the truth.

Groundwork can still give up on a record after eight bad tries in a row. Those are counted as
lost too, then retried once the way an admin would, to see whether anything is left.
Its numbers vary a little between runs because retries depend on real timing.
"""

import json
import random
import time
from collections import Counter
from datetime import UTC, datetime, timedelta

from . import db
from .config import DEMO_SECRET, Settings
from .connectors import connect
from .intake import accept
from .naive import Naive
from .queue import replay
from .reconcile import reconcile
from .simulator import Simulator
from .worker import Worker

FAULTS = {"fail_before": 0.08, "fail_after": 0.05, "rate_limit": 0.05}
REPEATED = 0.10   # share of webhooks the sender delivers twice
CRASH = 0.02      # chance the worker process dies at each risky moment

_FIRST = ["Ana", "Ben", "Chloe", "Dev", "Ella", "Farid", "Grace", "Hugo", "Isla", "Jack", "Kira", "Leo",
          "Mei", "Noah", "Olive", "Priya", "Quinn", "Ravi", "Sofia", "Theo"]
_LAST = ["Abbott", "Barker", "Chen", "Doyle", "Evans", "Fraser", "Gupta", "Hughes", "Irwin", "Jones",
         "Kaur", "Lewis", "Murphy", "Nguyen", "Owens", "Patel", "Reid", "Singh", "Tran", "Walsh"]
_TEXT = {"homes": "We want to build a new home on our block.",
         "wealth": "Looking at an investment property with good rental yield.",
         "finance": "Can you help us refinance our mortgage?"}


class Crash(BaseException):
    """The process dying. Not an Exception, so no handler can tidy up after it."""


def workload(rng: random.Random, people: int) -> tuple[list[tuple[dict, str]], dict]:
    """Events in the order they arrive, and the truth they describe."""
    start = datetime(2026, 1, 5, tzinfo=UTC)
    events, truth = [], {"people": people, "enquiries": set(), "deals": {}}
    for i in range(people):
        name = f"{_FIRST[i % 20]} {_LAST[(i // 20 + i) % 20]}"
        email = f"{name.replace(' ', '.').lower()}{i}@example.com"
        at = i * 10.0
        for n in range(2 if rng.random() < 0.25 else 1):  # a quarter write in again, months later
            brand = rng.choice(list(_TEXT))
            eid = f"enq-{i}-{n}"
            truth["enquiries"].add(eid)
            events.append((at + n * 200, {
                "id": eid, "type": "enquiry.received",
                "occurred_at": (start + timedelta(minutes=at)).isoformat(),
                "data": {"name": name, "email": email if n == 0 else email.upper(),
                         "phone": f"04915{i:05d}", "message": _TEXT[brand]}}, brand))
        if rng.random() < 0.3:
            ref = f"D{i}"
            stages = ["contract_signed", "finance_approved", "settled"][:rng.randint(1, 3)]
            truth["deals"][ref] = stages[-1]
            for n, m in enumerate(stages):
                # A late webhook can overtake the one after it.
                arrives = at + 300 + n * 5 + (8 if rng.random() < 0.15 else 0)
                events.append((arrives, {
                    "id": f"{ref}-{m}", "type": "deal.milestone",
                    "occurred_at": (start + timedelta(minutes=at + 300 + n)).isoformat(),
                    "data": {"deal_ref": ref, "email": email, "brand": "homes", "milestone": m}}, "homes"))
    for e in list(events):
        if rng.random() < REPEATED:
            events.append((e[0] + rng.uniform(0, 30), *e[1:]))
    events.sort(key=lambda e: e[0])
    return [(e, b) for _, e, b in events], truth


def score(sim: Simulator, truth: dict, id_of: dict | None = None) -> dict:
    """Count problems in what the outside systems ended up holding."""
    boards = Counter(i["cols"]["groundwork_id"] for i in sim.items.values() if i["board"] != "deals")
    if id_of:
        boards = Counter({id_of.get(k, k): n for k, n in boards.items()})
    people = Counter(c["properties"]["phone"][-8:] for c in sim.contacts.values())  # unique per person
    deals: dict[str, list] = {}
    for i in sim.items.values():
        if i["board"] == "deals":
            deals.setdefault(i["cols"]["groundwork_id"], []).append(i["cols"]["milestone"])
    return {
        "lost": len(truth["enquiries"] - boards.keys()) + len(truth["deals"].keys() - deals.keys()),
        "duplicates": sum(n - 1 for n in boards.values()) + sum(len(d) - 1 for d in deals.values())
        + sum(n - 1 for n in people.values()),
        "wrong_status": sum(d[0] != truth["deals"][r] for r, d in deals.items() if len(d) == 1),
        "missing_contacts": truth["people"] - len(people),
    }


def run_naive(seed: int, people: int, tries: int) -> tuple[dict, dict]:
    rng = random.Random(seed)
    events, truth = workload(rng, people)
    sim = Simulator(seed, **FAULTS)
    flow = Naive(connect(_settings(), sim.transport()), tries)
    for event, brand in events:
        if rng.random() < CRASH:
            sim.faults["process crash"] += 1
            continue  # it died holding this event, and nothing remembers it
        flow.handle(event, brand)
    return score(sim, truth), dict(sim.faults)


def run_groundwork(seed: int, people: int, url: str) -> tuple[dict, dict]:
    rng = random.Random(seed)
    events, truth = workload(rng, people)
    sim = Simulator(seed, **FAULTS)
    schema = f"gw_chaos_{seed}"
    db.fresh_schema(url, schema)
    pool = db.open_pool(url, 4, schema)
    crash_rng = random.Random(seed + 1)

    def hook(_point):
        if crash_rng.random() < CRASH:
            raise Crash()

    try:
        db.migrate(pool)
        conn = connect(_settings(), sim.transport())
        w = Worker(pool, conn, lease=1, base_delay=0.02, seed=seed, hook=hook)

        def work(f):
            try:
                f()
            except Crash:
                sim.faults["process crash"] += 1

        for event, _ in events:
            accept(pool, "chaos", event)
            work(w.run_once)
        while True:
            crashes = sim.faults["process crash"]
            work(lambda: w.drain(120))
            if sim.faults["process crash"] == crashes:
                break
        with pool.connection() as c:
            id_of = {str(r["id"]): r["external_id"] for r in c.execute(
                "select e.id, i.external_id from enquiries e join inbound_events i on i.id=e.event_id")}
            dead = [r["id"] for r in c.execute("select id from jobs where status='dead'")]
        result = score(sim, truth, id_of)
        sim.calm()
        time.sleep(2.1)  # reconcile ignores jobs that finished a moment ago
        found = reconcile(pool, conn, repair=False)["findings"]
        # What an admin does with the failures list: press "Try again" once things have settled.
        with pool.connection() as c:
            for job_id in dead:
                replay(c, job_id)
        w.hook = lambda point: None
        w.drain(60)
        after = sum(score(sim, truth, id_of).values())
        return {**result, "dead_jobs": len(dead), "reconcile_findings": len(found),
                "left_after_retry": after}, dict(sim.faults)
    finally:
        pool.close()


def _settings() -> Settings:
    return Settings(simulate=True, webhook_secret=DEMO_SECRET,
                    monday_boards={b: b for b in ("homes", "wealth", "finance", "deals")})


def experiment(url: str, seeds: int, people: int, progress=print) -> dict:
    from concurrent.futures import ThreadPoolExecutor

    ways = {
        "One flow, no retries": lambda s: run_naive(s, people, 1),
        "One flow, 3 tries per step": lambda s: run_naive(s, people, 3),
        "Groundwork": lambda s: run_groundwork(s, people, url),
    }
    totals = [workload(random.Random(s), people) for s in range(seeds)]
    records = sum(len(t["enquiries"]) + len(t["deals"]) for _, t in totals)
    out = {"seeds": seeds, "webhooks": sum(len(e) for e, _ in totals), "records": records,
           "people": people * seeds, "faults": {**FAULTS, "repeated": REPEATED, "crash": CRASH}, "ways": []}
    for name, f in ways.items():
        with ThreadPoolExecutor(3) as ex:
            runs = list(ex.map(f, range(seeds)))
        total, faults = Counter(), Counter()
        for r, fl in runs:
            total.update(r)
            faults.update(fl)
        out["ways"].append({"name": name, **{k: total[k] for r, _ in runs[:1] for k in r},
                            "faults_hit": dict(faults), "per_seed": [r for r, _ in runs]})
        progress(name, dict(total), dict(faults))
    return out


def save(result: dict, path) -> None:
    path.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
