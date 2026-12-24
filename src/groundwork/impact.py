"""What the automation has actually done, and an estimate of the hours it replaced."""

# Minutes a person spends on each step by hand. These are assumptions, not measurements:
# time the real team doing each one and replace them. The dashboard shows them.
MINUTES = {
    "hubspot.contact": ("Enter or update a contact in the CRM", 4),
    "monday.enquiry": ("Read an enquiry, pick the business, create the work item", 5),
    "monday.referral": ("Pass an enquiry to a second business", 5),
    "monday.deal": ("Update a deal's milestone", 2),
    "xero.invoice": ("Raise a draft invoice", 6),
    "mail.reply": ("Write a first reply", 5),
}
REVIEW_MINUTES = 1  # a person still spends this on each decision


# A record sent twice, such as after a repair, counts once: a person would have done it once.
def impact(c, days: int = 30) -> dict:
    window = "now() - make_interval(days => %s)"
    sent = {r["action"].removesuffix(".sent"): r["n"] for r in c.execute(
        "select action, count(distinct subject) n from audit_log "
        f"where action like '%%.sent' and at > {window} group by 1", (days,))}
    decided = c.execute(f"select count(*) n from approvals where decided_at > {window}",
                        (days,)).fetchone()["n"]
    rows = [{"kind": k, "label": label, "minutes_each": m, "count": sent.get(k, 0),
             "minutes": m * sent.get(k, 0)} for k, (label, m) in MINUTES.items()]
    saved = sum(r["minutes"] for r in rows) - decided * REVIEW_MINUTES
    speed = c.execute(
        f"""select percentile_cont(0.5) within group (order by s) p50,
                   percentile_cont(0.95) within group (order by s) p95 from (
              select extract(epoch from r.synced_at - i.received_at) s
              from enquiries e join inbound_events i on i.id=e.event_id
              join external_refs r on r.system='monday.enquiry' and r.local_id=e.id::text
              where i.received_at > {window}
                and not exists (select 1 from approvals a where a.kind='check_triage'
                                and a.key=e.id::text)) x""", (days,)).fetchone()
    kinds = c.execute(
        f"""select kind, count(*) filter (where status='approved') approved,
                   count(*) filter (where status='rejected') rejected,
                   count(*) filter (where status='pending') pending
            from approvals where created_at > {window} group by 1 order by 1""", (days,)).fetchall()
    dup = c.execute(f"select coalesce(sum(duplicates),0) n from inbound_events "
                    f"where received_at > {window}", (days,)).fetchone()["n"]
    return {"days": days, "steps": rows, "review_minutes_each": REVIEW_MINUTES, "decisions": decided,
            "hours_saved": round(max(saved, 0) / 60, 1), "repeat_webhooks_ignored": dup,
            "seconds_to_board": {k: round(v, 1) if v is not None else None for k, v in speed.items()},
            "approvals": kinds}
