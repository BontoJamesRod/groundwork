"""Compare what the outside systems hold with what they should hold.

Retries fix the failures we notice. This finds the ones nobody noticed: a record someone
deleted, a field edited by hand, a duplicate. Missing and changed records are queued to be
sent again. Duplicates and strays are only reported, because deleting is a person's call.
"""

from collections import defaultdict

from psycopg.types.json import Jsonb

from .queue import enqueue
from .worker import (
    audit,
    contact_fields,
    deal_fields,
    enquiry_fields,
    invoice_fields,
    referral_fields,
)


def _expected(c) -> dict[tuple[str, str], dict]:
    """(kind, key) -> the fields the outside record should have."""
    out = {}
    for r in c.execute("""select id from contacts k where merged_into is null and not on_hold and
                          exists (select 1 from enquiries where contact_id=k.id and intent<>'spam')"""):
        out["hubspot.contact", str(r["id"])] = contact_fields(c, r["id"])
    for r in c.execute("select id from enquiries where brand is not null and intent<>'spam'"):
        f = enquiry_fields(c, r["id"])
        out["monday.enquiry", str(r["id"])] = {**f["cols"], "_board": f["board"]}
    for r in c.execute("select ref from deals"):
        out["monday.deal", r["ref"]] = {**deal_fields(c, r["ref"])["cols"], "_board": "deals"}
    for r in c.execute("select * from approvals where status='approved' and "
                       "kind in ('share_with_brand','create_invoice')"):
        if r["kind"] == "create_invoice":
            f = invoice_fields(c, r["key"])
            out["xero.invoice", r["key"]] = {"cents": f["cents"], "_number": f["number"]}
        else:
            f = referral_fields(c, r["key"])
            out["monday.referral", r["key"]] = {**f["cols"], "_board": f["board"]}
    return out


def _actual(connectors) -> dict[str, dict[str, list[dict]]]:
    """place -> our id -> every record there carrying it."""
    out: dict = {"hubspot": defaultdict(list), "xero": defaultdict(list)}
    for r in connectors["hubspot"].list_all():
        if r["local_id"]:
            out["hubspot"][r["local_id"]].append(r)
    for board in connectors["monday"].boards:
        out[f"monday:{board}"] = defaultdict(list)
        for r in connectors["monday"].list_all(board):
            if r["local_id"]:
                out[f"monday:{board}"][r["local_id"]].append(r)
    for r in connectors["xero"].list_all():
        if r["fields"].get("Status") not in ("VOIDED", "DELETED"):
            out["xero"][r["local_id"]].append(r)
    return out


def _cents(invoice: dict) -> int:
    return round(sum(float(x["UnitAmount"]) * x["Quantity"] for x in invoice["LineItems"]) * 100)


def reconcile(pool, connectors, repair: bool = True) -> dict:
    # Read the outside first. Anything with a job waiting now, or finished since we began
    # reading, is skipped below instead of being reported as missing.
    with pool.connection() as c:
        began = c.execute("select now() - interval '2 seconds' t").fetchone()["t"]
    actual = _actual(connectors)
    findings, checked = [], 0
    with pool.connection() as c, c.transaction():
        c.execute("set transaction isolation level repeatable read")
        busy = {(r["kind"], r["key"]) for r in c.execute(
            "select kind, key from jobs where status in ('queued','running') "
            "or finished_at > %s", (began,))}
        # Still checked, but not resent: whatever stopped them needs a person first.
        gave_up = {(r["kind"], r["key"]) for r in c.execute(
            "select * from (select distinct on (kind, key) kind, key, status from jobs "
            "order by kind, key, id desc) j where status='dead'")}
        known = defaultdict(set)
        for (kind, key), want in _expected(c).items():
            system = kind.split(".")[0]
            place = f"monday:{want['_board']}" if system == "monday" else system
            remote_key = want.get("_number", key)
            known[place].add(remote_key)
            if (kind, key) in busy:
                continue
            checked += 1
            rows = actual[place].get(remote_key, [])
            if not rows:
                problem, fields = "missing", []
            elif len(rows) > 1:
                problem, fields = "duplicate", []
            else:
                have = rows[0]["fields"]
                if kind == "xero.invoice":
                    fields = [] if _cents(have) == want["cents"] else ["amount"]
                else:
                    fields = [k for k, v in want.items()
                              if not k.startswith("_") and (have.get(k) or "") != v]
                problem = "changed" if fields else None
            if not problem:
                continue
            # A changed invoice is accounting's business. Never overwrite it.
            fix = repair and problem in ("missing", "changed") and kind != "xero.invoice"
            fix = fix and (kind, key) not in gave_up
            if fix:
                c.execute("delete from external_refs where system=%s and local_id=%s", (kind, key))
                enqueue(c, kind, key)
            findings.append({"kind": kind, "key": key, "problem": problem, "fields": fields,
                             "sent_again": fix})
        for place, rows in actual.items():
            for key in rows.keys() - known[place]:
                kinds = {"hubspot": "hubspot.contact", "xero": "xero.invoice"}
                if any(k.split(".")[0] == place.split(":")[0] and b == key for k, b in busy):
                    continue
                findings.append({"kind": kinds.get(place, place), "key": key, "problem": "stray",
                                 "fields": [], "sent_again": False})
        run = c.execute("insert into reconcile_runs (checked, findings) values (%s,%s) returning *",
                        (checked, Jsonb(findings))).fetchone()
        audit(c, "system", "reconcile", str(run["id"]), checked=checked, findings=len(findings))
    return run
