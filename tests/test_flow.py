import threading

import psycopg
import pytest

from groundwork import chaos
from groundwork.approvals import Conflict, NotAllowed, decide
from groundwork.intake import purge
from groundwork.queue import claim, enqueue, finish, replay
from groundwork.reconcile import reconcile
from groundwork.worker import LostLease, Worker

ADMIN = {"name": "Alex", "role": "admin"}
HOMES = {"name": "Hana", "role": "homes"}
ACCOUNTS = {"name": "Ash", "role": "accounts"}


def test_enquiry_reaches_both_systems(kit):
    kit.enquiry()
    assert [c["properties"]["email"] for c in kit.sim.contacts.values()] == ["ana@example.com"]
    assert [i["board"] for i in kit.sim.items.values()] == ["homes"]
    assert not kit.sim.emails  # nobody approved a reply


def test_repeated_webhook_changes_nothing(kit):
    assert kit.enquiry(id="same")["duplicate"] is False
    assert kit.enquiry(id="same")["duplicate"] is True
    assert len(kit.sim.items) == 1 and kit.q("select count(*) n from enquiries")[0]["n"] == 1


def test_same_person_written_differently_is_one_contact(kit):
    kit.enquiry(name="William Chen", email="w.chen@gmail.com", phone="0491570156")
    kit.enquiry(name="Bill Chen", email="wchen+homes@gmail.com", phone=None)
    kit.enquiry(name="W Chen", email=None, phone="+61 491 570 156")
    assert len(kit.sim.contacts) == 1 and len(kit.sim.items) == 3


def test_couple_sharing_an_email_waits_for_a_person(kit):
    kit.enquiry(name="Priya Raman")
    kit.enquiry(name="Tom Raman", phone=None)
    assert len(kit.sim.contacts) == 1  # Tom is held back, not merged and not pushed
    [a] = kit.ask("merge_contacts")
    decide(kit.pool, a["id"], False, ADMIN)
    kit.worker.drain()
    props = [c["properties"] for c in kit.sim.contacts.values()]
    assert {p["firstname"] for p in props} == {"Priya", "Tom"}
    assert sum("email" in p for p in props) == 1  # HubSpot would reject the second one
    kit.settle()
    assert reconcile(kit.pool, kit.conn)["findings"] == []


def test_merge_moves_enquiries(kit):
    kit.enquiry(name="Ana Reid")
    kit.enquiry(name="Anastasia Papadopoulos", phone=None)
    [a] = kit.ask("merge_contacts")
    decide(kit.pool, a["id"], True, ADMIN)
    kit.worker.drain()
    assert len(kit.sim.contacts) == 1
    assert len({r["contact_id"] for r in kit.q("select contact_id from enquiries")}) == 1


def test_unclear_enquiry_waits_then_goes_where_it_is_sent(kit):
    kit.enquiry(message="Can someone call me please?")
    assert not kit.sim.items and not kit.ask("send_reply")
    [a] = kit.ask("check_triage")
    with pytest.raises(Conflict):
        decide(kit.pool, a["id"], True, ADMIN)
    decide(kit.pool, a["id"], True, ADMIN, {"brand": "finance"})
    kit.worker.drain()
    assert [i["board"] for i in kit.sim.items.values()] == ["finance"]
    assert len(kit.ask("send_reply")) == 1


def test_spam_goes_nowhere(kit):
    kit.enquiry(message="Rank #1 with our SEO and backlinks package")
    assert not kit.sim.items and not kit.sim.contacts and not kit.q("select 1 from approvals")


def test_reply_is_sent_once_and_only_after_approval(kit):
    kit.enquiry()
    [a] = kit.ask("send_reply")
    with pytest.raises(Conflict, match="guarantee"):
        decide(kit.pool, a["id"], True, HOMES, {"reply": "We guarantee you will love it, talk to you soon."})
    decide(kit.pool, a["id"], True, HOMES)
    with pytest.raises(Conflict, match="already approved"):
        decide(kit.pool, a["id"], True, ADMIN)
    kit.worker.drain()
    assert len(kit.sim.emails) == 1


def test_people_only_decide_for_their_own_business(kit):
    kit.enquiry(message="Can you refinance our mortgage?")
    [a] = kit.ask("send_reply")
    with pytest.raises(NotAllowed):
        decide(kit.pool, a["id"], True, HOMES)


def test_sharing_needs_the_customers_consent(kit):
    both = "We want to build a new home, build on our land, and we need a loan."
    kit.enquiry(message=both, consent=False)
    assert not kit.ask("share_with_brand")
    kit.enquiry(message=both, consent=True)
    [a] = kit.ask("share_with_brand")
    decide(kit.pool, a["id"], True, HOMES)
    kit.worker.drain()
    assert sorted(i["board"] for i in kit.sim.items.values()) == ["finance", "homes", "homes"]


def test_late_milestone_does_not_move_a_deal_backwards(kit):
    kit.enquiry()
    kit.milestone("settled", "2026-03-03T00:00:00+00:00", fee=250000)
    kit.milestone("finance_approved", "2026-02-01T00:00:00+00:00")
    [deal] = [i for i in kit.sim.items.values() if i["board"] == "deals"]
    assert deal["cols"]["milestone"] == "settled"
    assert not kit.sim.invoices
    [a] = kit.ask("create_invoice")
    with pytest.raises(NotAllowed):
        decide(kit.pool, a["id"], True, HOMES)
    decide(kit.pool, a["id"], True, ACCOUNTS)
    kit.worker.drain()
    [inv] = kit.sim.invoices.values()
    assert inv["Status"] == "DRAFT" and inv["LineItems"][0]["UnitAmount"] == "2500.00"


def test_xero_token_is_reused_then_renewed(kit, monkeypatch):
    from groundwork.connectors import xero
    now = [1000.0]
    monkeypatch.setattr(xero.time, "monotonic", lambda: now[0])
    kit.conn["xero"].list_all()
    first = kit.sim.xero_token
    now[0] += 1700
    kit.conn["xero"].list_all()
    assert kit.sim.xero_token == first
    now[0] += 60  # inside the last minute of its 30
    kit.conn["xero"].list_all()
    assert kit.sim.xero_token != first


def test_milestone_before_its_enquiry_waits(kit):
    kit.milestone("contract_signed", "2026-03-03T00:00:00+00:00", run=False)
    kit.worker.run_once()
    assert kit.q("select status, last_error from jobs")[0] == {
        "status": "queued", "last_error": "no contact with this email yet"}
    kit.enquiry()
    assert any(i["board"] == "deals" for i in kit.sim.items.values())


def test_rejected_token_stops_at_once_and_can_be_retried(kit):
    kit.sim.locked_out.add("api.monday.com")
    kit.enquiry()
    [job] = kit.q("select * from jobs where status='dead'")
    assert job["attempts"] == 1 and job["last_error"] == "monday: HTTP 401"
    kit.sim.locked_out.clear()
    kit.settle()
    [f] = reconcile(kit.pool, kit.conn)["findings"]  # reported, but left for the admin to retry
    assert f["problem"] == "missing" and not f["sent_again"]
    with kit.pool.connection() as c:
        assert replay(c, job["id"]) and not replay(c, job["id"])
    kit.worker.drain()
    assert len(kit.sim.items) == 1


def test_retries_run_out(kit):
    kit.sim.fail_before = 1.0
    kit.enquiry()
    assert {j["attempts"] for j in kit.q("select attempts from jobs where status='dead'")} == {8}


@pytest.mark.parametrize("point", ["claimed", "processed", "sent"])
def test_crash_loses_and_repeats_nothing(kit, point):
    crashed = []

    def hook(p):
        if p == point and not crashed:
            crashed.append(p)
            raise chaos.Crash()

    w = Worker(kit.pool, kit.conn, lease=0.2, base_delay=0.01, hook=hook)
    kit.enquiry(run=False)
    with pytest.raises(chaos.Crash):
        w.drain()
    w.drain()
    assert crashed and len(kit.sim.items) == 1 and len(kit.sim.contacts) == 1
    assert kit.q("select count(*) n from enquiries")[0]["n"] == 1


def test_a_worker_that_lost_its_job_cannot_finish_it(kit):
    with kit.pool.connection() as c:
        enqueue(c, "x", "1")
    old = claim(kit.pool, -1)  # its lease is already over
    new = claim(kit.pool, 30)
    assert new["id"] == old["id"]
    with kit.pool.connection() as c:
        with pytest.raises(LostLease):
            finish(c, old)
        finish(c, new)


def test_many_workers_at_once(kit):
    for i in range(24):  # six people, four enquiries each
        kit.enquiry(name=f"Person Number{i % 6}", email=f"p{i % 6}@example.com", phone=None, run=False)
    ws = [threading.Thread(target=Worker(kit.pool, kit.conn, base_delay=0.01).drain) for _ in range(4)]
    [t.start() for t in ws]
    [t.join() for t in ws]
    assert len(kit.sim.contacts) == 6 and len(kit.sim.items) == 24


def test_reconcile_finds_what_nobody_noticed(kit):
    for i in range(4):
        kit.enquiry(name=f"P{i} Example{i}", email=f"p{i}@example.com", phone=None)
    a, b, c, _ = kit.sim.items.values()
    del kit.sim.items[a["id"]]
    b["cols"]["urgency"] = "edited by hand"
    kit.sim.items["dup"] = {**c, "id": "dup"}
    kit.sim.items["odd"] = {**c, "id": "odd", "cols": {"groundwork_id": "nobody"}}
    kit.settle()
    found = reconcile(kit.pool, kit.conn)["findings"]
    assert sorted(f["problem"] for f in found) == ["changed", "duplicate", "missing", "stray"]
    kit.worker.drain()
    kit.settle()
    left = reconcile(kit.pool, kit.conn)["findings"]
    assert sorted(f["problem"] for f in left) == ["duplicate", "stray"]  # those are for a person


def test_nothing_sensitive_is_stored(kit):
    kit.enquiry(message="Refinance my mortgage, TFN 123 456 782, card 4111 1111 1111 1111")
    stored = str(kit.q("select * from inbound_events")) + str(kit.q("select * from enquiries"))
    assert "123 456 782" not in stored and "4111" not in stored
    log = str(kit.q("select * from audit_log")) + str(kit.q("select * from jobs"))
    assert "Ana" not in log and "example.com" not in log


def test_a_deal_reference_that_looks_like_a_tax_number_survives(kit):
    kit.enquiry()
    kit.milestone("contract_signed", "2026-03-03T00:00:00+00:00", ref="123456782")
    assert kit.q("select ref from deals")[0]["ref"] == "123456782"


def test_purge_keeps_what_is_still_needed(kit):
    kit.enquiry()
    kit.enquiry(email="b@example.com", phone=None, run=False)
    kit.q("update inbound_events set received_at = now() - interval '100 days'")
    assert purge(kit.pool, 90) == 1  # the second has not been read yet
    assert purge(kit.pool, 90) == 0
    kit.worker.drain()
    assert kit.q("select count(*) n from enquiries")[0]["n"] == 2


def test_audit_log_cannot_be_changed(kit):
    kit.enquiry()
    for sql in ("delete from audit_log", "update audit_log set actor='x'"):
        with pytest.raises(psycopg.errors.RaiseException):
            kit.q(sql)


def test_reliability_experiment_can_fail(url, monkeypatch):
    """Take away one safeguard and the experiment must notice, or its zeros mean nothing."""
    good, _ = chaos.run_groundwork(0, 40, url)
    assert good["duplicates"] == good["wrong_status"] == good["left_after_retry"] == 0
    assert good["lost"] <= good["dead_jobs"]  # anything missing is on the admin's list
    from groundwork.connectors import Monday
    real = Monday._gql
    monkeypatch.setattr(Monday, "_gql", lambda self, op, q, **v:
                        {"items_page_by_column_values": {"items": []}} if op == "Find"
                        else real(self, op, q, **v))
    broken, _ = chaos.run_groundwork(0, 40, url)
    assert broken["duplicates"] > 0 and broken["reconcile_findings"] > 0
