"""Do the queued work: turn events into records, and push records to other systems."""

import hashlib
import json
import logging
import random
import time

from psycopg.types.json import Jsonb

from .connectors import Permanent, Transient
from .matching import find_match, norm_email, norm_phone
from .queue import LostLease, NotYet, claim, enqueue, fail, finish
from .triage import triage

log = logging.getLogger("groundwork")


def audit(c, actor: str, action: str, subject: str, **detail) -> None:
    """Keep personal details out of `detail`: this table can never be edited."""
    c.execute("insert into audit_log (actor, action, subject, detail) values (%s,%s,%s,%s)",
              (actor, action, subject, Jsonb(detail)))


def ask(c, kind: str, key: str, brand: str | None, **subject) -> None:
    c.execute("""insert into approvals (kind, key, brand, subject) values (%s,%s,%s,%s)
                 on conflict (kind, key) do nothing""", (kind, key, brand, Jsonb(subject)))


def current_contact(c, contact_id) -> dict:
    """Follow merges to the contact that is still in use."""
    row = c.execute("select * from contacts where id=%s", (contact_id,)).fetchone()
    while row["merged_into"]:
        row = c.execute("select * from contacts where id=%s", (row["merged_into"],)).fetchone()
    return row


def push_enquiry(c, e: dict) -> None:
    """Queue everything the outside systems need to know about an enquiry."""
    if e["intent"] == "spam":
        return
    if not current_contact(c, e["contact_id"])["on_hold"]:
        enqueue(c, "hubspot.contact", str(e["contact_id"]))
    if e["brand"]:
        enqueue(c, "monday.enquiry", str(e["id"]))


def ask_follow_ups(c, e: dict) -> None:
    """The questions that only make sense once we know the business."""
    if e["intent"] in ("spam", "supplier"):
        return
    t, key = e["triage"], str(e["id"])
    if t["reply"] and current_contact(c, e["contact_id"])["email"]:
        ask(c, "send_reply", key, e["brand"], enquiry_id=key, reply=t["reply"])
    for other in t["also"]:
        # Without consent we do not even raise the idea of passing details across.
        if e["consent_share"] and other != e["brand"]:
            ask(c, "share_with_brand", f"{key}:{other}", e["brand"], enquiry_id=key, to=other)


class Worker:
    def __init__(self, pool, connectors: dict, model=None, lease: float = 180,
                 base_delay: float = 2, seed: int | None = None, hook=None):
        self.pool, self.x, self.model = pool, connectors, model
        self.lease, self.base_delay = lease, base_delay
        self.rng = random.Random(seed)
        self.hook = hook or (lambda point: None)  # lets tests crash us at awkward moments

    def run_once(self) -> bool:
        """Do one job. False if nothing was ready."""
        job = claim(self.pool, self.lease)
        if job is None:
            return False
        self.hook("claimed")
        try:
            if job["attempts"] > job["max_attempts"]:
                raise Permanent("gave up: the worker stopped part-way on every attempt")
            if job["kind"] == "process":
                self._process(job)
            else:
                self._deliver(job)
        except LostLease:
            log.warning("job %s: lease expired, changes undone", job["id"])
        except Exception as e:
            if not isinstance(e, (Transient, Permanent)):
                log.exception("job %s (%s) hit an unexpected error", job["id"], job["kind"])
                # The message could quote customer data, so record only the type.
                e = Permanent(f"unexpected {type(e).__name__}, see the worker log")
            status = fail(self.pool, job, e, self.base_delay, self.rng)
            log.info("job %s (%s): %s, now %s", job["id"], job["kind"], e, status)
        return True

    def run_forever(self, stop, idle: float = 1.0) -> None:
        while not stop.is_set():
            try:
                if not self.run_once():
                    stop.wait(idle)
            except Exception:  # e.g. the database went away for a moment
                log.exception("worker loop")
                stop.wait(5)

    def drain(self, timeout: float = 60) -> None:
        """Run until nothing is waiting, including retries scheduled for later."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.run_once():
                continue
            with self.pool.connection() as c:
                if not c.execute("select 1 from jobs where status in ('queued','running') limit 1"
                                 ).fetchone():
                    return
            time.sleep(0.01)
        raise TimeoutError("jobs still waiting")

    # Events -> our records

    def _process(self, job: dict) -> None:
        with self.pool.connection() as c:
            ev = c.execute("select * from inbound_events where id=%s", (int(job["key"]),)).fetchone()
        if ev["purged_at"]:
            raise Permanent("the event's contents were deleted under the retention policy")
        if ev["type"] == "enquiry.received":
            # Ask the model before opening a transaction, because it can be slow.
            t = triage(ev["payload"]["message"], [ev["payload"]["name"]], self.model)
            with self.pool.connection() as c, c.transaction():
                self._save_enquiry(c, ev, t)
                finish(c, job)
        else:
            with self.pool.connection() as c, c.transaction():
                self._save_milestone(c, ev)
                finish(c, job)
        self.hook("processed")

    def _save_enquiry(self, c, ev: dict, t) -> None:
        p = ev["payload"]
        email, phone = norm_email(p["email"]), norm_phone(p["phone"])
        # One at a time, so two enquiries from a new person cannot both create them.
        c.execute("select pg_advisory_xact_lock(711002)")
        near = c.execute(
            "select * from contacts where merged_into is null and (email_norm=%s or phone=%s)",
            (email, phone)).fetchall()
        m = find_match(p["name"], email, phone, near)
        if m.contact_id:
            contact_id = m.contact_id
            # Fill gaps only. We never overwrite what we have with something newer but unverified.
            c.execute("""update contacts set email_norm=case when email is null then %s else email_norm end,
                           email=coalesce(email,%s), phone=coalesce(phone,%s), state=coalesce(state,%s),
                           updated_at=now() where id=%s""",
                      (email, p["email"], phone, p["state"], contact_id))
        else:
            contact_id = c.execute(
                """insert into contacts (full_name, email, email_norm, phone, state, on_hold)
                   values (%s,%s,%s,%s,%s,%s) returning id""",
                (p["name"], p["email"], email, phone, p["state"], bool(m.ask_about))).fetchone()["id"]
        info = {**t.as_dict(), "matched": m.reason, "removed": p.get("removed", [])}
        e = c.execute(
            """insert into enquiries (event_id, contact_id, brand, intent, urgency, message,
                                      consent_share, triage)
               values (%s,%s,%s,%s,%s,%s,%s,%s) returning *""",
            (ev["id"], contact_id, None if t.needs_person else t.brand, t.intent, t.urgency,
             p["message"], p["consent_share"], Jsonb(info))).fetchone()
        if m.ask_about:
            a, b = sorted((str(m.ask_about), str(contact_id)))
            ask(c, "merge_contacts", f"{a}:{b}", None, keep=str(m.ask_about) if not m.contact_id
                else str(contact_id), other=str(contact_id) if not m.contact_id else str(m.ask_about),
                reason=m.reason)
        if t.needs_person:
            ask(c, "check_triage", str(e["id"]), None, enquiry_id=str(e["id"]),
                suggested=t.brand, why=t.why)
        else:
            ask_follow_ups(c, e)
        push_enquiry(c, e)
        audit(c, "system", "enquiry.saved", str(e["id"]), read_by=t.read_by, brand=e["brand"],
              intent=t.intent, needs_person=t.needs_person, matched=m.reason)

    def _save_milestone(self, c, ev: dict) -> None:
        p = ev["payload"]
        who = c.execute(
            """select id from contacts where email_norm=%s and merged_into is null
               order by on_hold, created_at limit 1""", (norm_email(p["email"]),)).fetchone()
        if not who:
            raise NotYet("no contact with this email yet")
        # Webhooks arrive in any order. Only a later milestone may replace an earlier one.
        c.execute(
            """insert into deals (ref, contact_id, brand, milestone, milestone_at, fee_cents)
               values (%s,%s,%s,%s,%s,%s)
               on conflict (ref) do update set milestone=excluded.milestone,
                 milestone_at=excluded.milestone_at, updated_at=now(),
                 fee_cents=coalesce(excluded.fee_cents, deals.fee_cents)
               where deals.milestone_at < excluded.milestone_at""",
            (p["deal_ref"], who["id"], p["brand"], p["milestone"], ev["occurred_at"], p["fee_cents"]))
        enqueue(c, "monday.deal", p["deal_ref"])
        if p["milestone"] == "settled" and p["fee_cents"]:
            ask(c, "create_invoice", p["deal_ref"], p["brand"], deal_ref=p["deal_ref"],
                fee_cents=p["fee_cents"])
        audit(c, "system", "deal.milestone", p["deal_ref"], milestone=p["milestone"])

    # Our records -> outside systems

    def _deliver(self, job: dict) -> None:
        kind, key = job["kind"], job["key"]
        system = kind.split(".")[0]
        with self.pool.connection() as c, c.transaction():
            # One delivery per record at a time, so an older one cannot land last.
            c.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{kind}:{key}",))
            content, send = getattr(self, "_" + kind.replace(".", "_"))(c, key)
            if content is not None:
                digest = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
                ref = c.execute("select * from external_refs where system=%s and local_id=%s",
                                (kind, key)).fetchone()
                if not ref or ref["content_hash"] != digest:
                    external_id = send(self.x[system], content)
                    self.hook("sent")  # the worst moment to crash: done there, not recorded here
                    c.execute(
                        """insert into external_refs (system, local_id, external_id, content_hash)
                           values (%s,%s,%s,%s) on conflict (system, local_id) do update
                           set external_id=excluded.external_id, content_hash=excluded.content_hash,
                               synced_at=now()""", (kind, key, external_id, digest))
                    audit(c, "system", f"{kind}.sent", key)
            finish(c, job)

    def _hubspot_contact(self, c, key):
        return contact_fields(c, key), lambda x, f: x.upsert(key, f)

    def _monday_enquiry(self, c, key):
        f = enquiry_fields(c, key)
        return f, lambda x, f: x.upsert(f["board"], key, f["name"], f["cols"])

    def _monday_referral(self, c, key):
        f = referral_fields(c, key)
        return f, lambda x, f: x.upsert(f["board"], key, f["name"], f["cols"])

    def _monday_deal(self, c, key):
        f = deal_fields(c, key)
        return f, lambda x, f: x.upsert("deals", key, f["name"], f["cols"])

    def _xero_invoice(self, c, key):
        f = invoice_fields(c, key)
        return f, lambda x, f: x.draft_invoice(**f, key=f"groundwork-invoice-{key}")

    def _mail_reply(self, c, key):
        a = c.execute("select * from approvals where id=%s and status='approved'", (key,)).fetchone()
        e = c.execute("select * from enquiries where id=%s", (a["subject"]["enquiry_id"],)).fetchone()
        to = current_contact(c, e["contact_id"])["email"]
        if not to:
            raise Permanent("this contact has no email address")
        return ({"to": to, "subject": "Your enquiry", "text": a["subject"]["reply"]},
                lambda x, f: x.send(**f, key=f"groundwork-reply-{key}"))


# What each outside record should contain, worked out from our database alone. Delivery
# sends these and reconciliation checks them, so the two can never disagree.

def contact_fields(c, key: str) -> dict | None:
    p = c.execute("select * from contacts where id=%s", (key,)).fetchone()
    if p["merged_into"] or p["on_hold"]:
        return None
    first, _, last = p["full_name"].partition(" ")
    f = {"firstname": first, "lastname": last, "phone": p["phone"] or "", "state": p["state"] or ""}
    if p["email"]:
        # HubSpot allows an email on one contact only. If two people really do share one,
        # the first keeps it and the second is saved without.
        owner = c.execute("""select id from contacts where lower(email)=lower(%s)
                             and merged_into is null and not on_hold
                             order by created_at, id limit 1""", (p["email"],)).fetchone()
        if owner["id"] == p["id"]:
            f["email"] = p["email"]
    return f


def enquiry_fields(c, key: str) -> dict | None:
    e = c.execute("select * from enquiries where id=%s", (key,)).fetchone()
    if not e["brand"] or e["intent"] == "spam":
        return None
    who = current_contact(c, e["contact_id"])
    facts = "; ".join(f"{f['field']}: {f['quote']}" for f in e["triage"]["facts"])
    # The message itself stays here. The board gets what a consultant needs to pick up the phone.
    return {"board": e["brand"], "name": who["full_name"],
            "cols": {"intent": e["intent"], "urgency": e["urgency"], "facts": facts}}


def referral_fields(c, key: str) -> dict:
    enquiry_id, brand = key.split(":")
    f = enquiry_fields(c, enquiry_id)
    return {**f, "board": brand, "cols": {**f["cols"], "facts": f"Referred by {f['board']}. "
                                          + f["cols"]["facts"]}}


def deal_fields(c, key: str) -> dict:
    d = c.execute("select * from deals where ref=%s", (key,)).fetchone()
    return {"name": key, "cols": {"brand": d["brand"], "milestone": d["milestone"]}}


def invoice_fields(c, key: str) -> dict:
    a = c.execute("select * from approvals where kind='create_invoice' and key=%s and status='approved'",
                  (key,)).fetchone()
    return {"number": f"GW-{key}", "contact": f"Referral fees ({a['brand']})",
            "description": f"Referral fee for deal {key}", "cents": a["subject"]["fee_cents"]}
