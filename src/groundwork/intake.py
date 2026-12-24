"""Accept webhooks: check who sent them, scrub them, save them once, queue the work."""

import hashlib
import hmac
import time
from datetime import UTC, datetime

from psycopg.types.json import Jsonb

from .config import BRANDS
from .pii import scrub
from .queue import enqueue

MILESTONES = ("contract_signed", "finance_approved", "settled")
MAX_AGE = 300  # seconds


class BadEvent(ValueError):
    pass


def sign(secret: str, body: bytes, at: int | None = None) -> str:
    at = int(time.time()) if at is None else at
    mac = hmac.new(secret.encode(), f"{at}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={at},v1={mac}"


def signature_ok(secret: str, body: bytes, header: str) -> bool:
    """The timestamp is part of what is signed, so an old request cannot be replayed."""
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        at = int(parts["t"])
    except (ValueError, KeyError):
        return False
    if abs(time.time() - at) > MAX_AGE:
        return False
    return hmac.compare_digest(sign(secret, body, at).encode(), header.encode())


def validate(event: dict) -> dict:
    """Return a clean copy holding only the fields we use, or raise BadEvent."""
    def text(d, k, limit, required=False):
        v = d.get(k)
        if v is None or (isinstance(v, str) and not v.strip()):
            if required:
                raise BadEvent(f"{k} is required")
            return None
        if not isinstance(v, str) or len(v) > limit:
            raise BadEvent(f"{k} must be text of at most {limit} characters")
        return v.strip()

    if not isinstance(event, dict) or not isinstance(event.get("data"), dict):
        raise BadEvent("expected an object with id, type and data")
    d = event["data"]
    out = {"id": text(event, "id", 200, True), "type": text(event, "type", 50, True)}
    try:
        when = datetime.fromisoformat(event["occurred_at"]) if event.get("occurred_at") else None
    except (ValueError, TypeError) as e:
        raise BadEvent("occurred_at must be an ISO 8601 time") from e
    if when and when.tzinfo is None:
        raise BadEvent("occurred_at needs a time zone")
    out["occurred_at"] = when or datetime.now(UTC)

    if out["type"] == "enquiry.received":
        data = {"name": text(d, "name", 200, True), "email": text(d, "email", 254),
                "phone": text(d, "phone", 40), "state": text(d, "state", 40),
                "message": text(d, "message", 5000, True),
                # Only a real true counts. A missing or odd value is not consent.
                "consent_share": d.get("consent_share") is True}
        if not data["email"] and not data["phone"]:
            raise BadEvent("an email or phone is required")
    elif out["type"] == "deal.milestone":
        data = {"deal_ref": text(d, "deal_ref", 60, True), "email": text(d, "email", 254, True),
                "brand": text(d, "brand", 20, True), "milestone": text(d, "milestone", 40, True)}
        if data["brand"] not in BRANDS:
            raise BadEvent(f"brand must be one of {', '.join(BRANDS)}")
        if data["milestone"] not in MILESTONES:
            raise BadEvent(f"milestone must be one of {', '.join(MILESTONES)}")
        fee = d.get("fee_cents")
        if fee is not None and (type(fee) is not int or not 0 < fee <= 100_000_000):
            raise BadEvent("fee_cents must be a positive whole number")
        data["fee_cents"] = fee
    else:
        raise BadEvent(f"unknown event type {out['type']!r}")
    out["data"] = data
    return out


def accept(pool, source: str, event: dict) -> dict:
    """Save and queue one event. Sending the same one again is harmless."""
    e = validate(event)
    data, removed = e["data"], []
    # Free text only. One in eleven 9-digit numbers passes the tax file number check, so
    # scrubbing a deal reference or phone would sometimes destroy it.
    for field in ("name", "message"):
        if data.get(field):
            data[field], found = scrub(data[field])
            removed += found
    with pool.connection() as c, c.transaction():
        row = c.execute(
            """insert into inbound_events (source, external_id, type, payload, occurred_at)
               values (%s,%s,%s,%s,%s)
               on conflict (source, external_id)
               do update set duplicates = inbound_events.duplicates + 1
               returning id, duplicates""",
            (source, e["id"], e["type"], Jsonb({**data, "removed": removed}), e["occurred_at"]),
        ).fetchone()
        if row["duplicates"] == 0:
            enqueue(c, "process", str(row["id"]))
    return {"accepted": True, "duplicate": row["duplicates"] > 0}


def purge(pool, days: int) -> int:
    """Delete the raw contents of old webhooks, except any still waiting to be read."""
    with pool.connection() as c, c.transaction():
        n = c.execute(
            """update inbound_events set payload='{}', purged_at=now()
               where purged_at is null and received_at < now() - make_interval(days => %s)
                 and not exists (select 1 from jobs where kind='process'
                   and key=inbound_events.id::text and status in ('queued','running','dead'))""",
            (days,)).rowcount
        c.execute("insert into audit_log (actor, action, subject, detail) values ('system','purge',%s,%s)",
                  ("inbound_events", Jsonb({"days": days, "count": n})))
    return n
