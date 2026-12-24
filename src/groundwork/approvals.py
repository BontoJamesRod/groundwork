"""Decisions that need a person, and what happens after they are made."""

from psycopg.types.json import Jsonb

from .config import BRANDS
from .queue import enqueue
from .triage import check_reply
from .worker import ask_follow_ups, audit, current_contact, push_enquiry


class NotAllowed(Exception):
    pass


class Conflict(Exception):
    pass


def may_decide(user: dict, a: dict) -> bool:
    if user["role"] == "admin":
        return True
    if a["kind"] == "create_invoice":
        return user["role"] == "accounts"
    if a["kind"] in ("merge_contacts", "check_triage"):
        return False  # these span businesses
    return user["role"] == a["brand"]


def decide(pool, approval_id: str, approve: bool, user: dict, changes: dict | None = None) -> dict:
    """changes: an edited `reply`, or the `brand` when checking a triage."""
    changes = changes or {}
    with pool.connection() as c, c.transaction():
        a = c.execute("select * from approvals where id=%s for update", (approval_id,)).fetchone()
        if not a or not may_decide(user, a):
            raise NotAllowed()  # same answer either way, so ids cannot be probed
        if a["status"] != "pending":
            raise Conflict(f"already {a['status']} by {a['decided_by']}")
        s = a["subject"]
        edited = False
        if a["kind"] == "send_reply" and approve and changes.get("reply", s["reply"]) != s["reply"]:
            s, edited = {**s, "reply": str(changes["reply"]).strip()}, True
            msg = c.execute("select message from enquiries where id=%s", (s["enquiry_id"],)).fetchone()
            # A person may write numbers we cannot check, but not the banned claims.
            bad = [p for p in check_reply(s["reply"], msg["message"]) if not p.startswith("mentions")]
            if bad:
                raise Conflict("the reply " + "; ".join(bad))
        if a["kind"] == "check_triage" and approve:
            brand = changes.get("brand") or s.get("suggested")
            if brand not in BRANDS:
                raise Conflict("choose which business this enquiry is for")
            edited = brand != s.get("suggested")
            s = {**s, "brand": brand}
        a = c.execute(
            """update approvals set status=%s, decided_by=%s, decided_at=now(), subject=%s
               where id=%s returning *""",
            ("approved" if approve else "rejected", user["name"], Jsonb(s), approval_id)).fetchone()
        _apply(c, a, approve)
        audit(c, user["name"], f"{a['kind']}.{a['status']}", str(a["id"]), edited=edited)
        return a


def _apply(c, a: dict, approve: bool) -> None:
    s, kind = a["subject"], a["kind"]
    if kind == "merge_contacts":
        _settle_contacts(c, s, approve)
    elif kind == "check_triage":
        # Rejecting means "this is not a real enquiry".
        e = c.execute("update enquiries set brand=%s, intent=case when %s then intent else 'spam' end "
                      "where id=%s returning *", (s.get("brand"), approve, s["enquiry_id"])).fetchone()
        if approve and e["intent"] == "spam":  # the model said spam and the person disagreed
            e = c.execute("update enquiries set intent='new_enquiry' where id=%s returning *",
                          (e["id"],)).fetchone()
        ask_follow_ups(c, e)
        push_enquiry(c, e)
    elif approve and kind == "send_reply":
        enqueue(c, "mail.reply", str(a["id"]))
    elif approve and kind == "create_invoice":
        enqueue(c, "xero.invoice", a["key"])
    elif approve and kind == "share_with_brand":
        _share(c, s)


def _settle_contacts(c, s: dict, same_person: bool) -> None:
    c.execute("select pg_advisory_xact_lock(711002)")
    keep, other = current_contact(c, s["keep"]), current_contact(c, s["other"])
    if same_person and keep["id"] != other["id"]:
        c.execute("update enquiries set contact_id=%s where contact_id=%s", (keep["id"], other["id"]))
        c.execute("update deals set contact_id=%s where contact_id=%s", (keep["id"], other["id"]))
        c.execute("""update contacts set email=coalesce(email,%s), email_norm=coalesce(email_norm,%s),
                       phone=coalesce(phone,%s), state=coalesce(state,%s), updated_at=now()
                     where id=%s""",
                  (other["email"], other["email_norm"], other["phone"], other["state"], keep["id"]))
        c.execute("update contacts set merged_into=%s, on_hold=false where id=%s",
                  (keep["id"], other["id"]))
    c.execute("update contacts set on_hold=false where id in (%s,%s)", (keep["id"], other["id"]))
    for e in c.execute("select * from enquiries where contact_id in (%s,%s)",
                       (keep["id"], other["id"])).fetchall():
        push_enquiry(c, e)


def _share(c, s: dict) -> None:
    """Open the same enquiry with a second business, as its own record."""
    e = c.execute("select * from enquiries where id=%s", (s["enquiry_id"],)).fetchone()
    if not e["consent_share"]:
        raise Conflict("the customer has not agreed to share their details")
    enqueue(c, "monday.referral", f"{e['id']}:{s['to']}")
