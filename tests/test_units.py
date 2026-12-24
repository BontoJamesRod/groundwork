import json

import pytest

from groundwork.intake import BadEvent, sign, signature_ok, validate
from groundwork.matching import find_match, names_fit, norm_email, norm_phone
from groundwork.pii import redact, restore, scrub
from groundwork.triage import check_reply, parse, read_with_rules, standard_reply, triage


@pytest.mark.parametrize("raw,want", [
    ("0491 570 156", "+61491570156"), ("+61 491 570 156", "+61491570156"),
    ("(03) 5550 1234", "+61355501234"), ("61491570156", "+61491570156"), ("0061 491 570 156", "+61491570156"),
    ("12345", None), ("", None), (None, None), ("+1 415 555 0100", None)])
def test_phone(raw, want):
    assert norm_phone(raw) == want


def test_email():
    assert norm_email(" J.Doe+homes@GMail.com ") == "jdoe@gmail.com"
    assert norm_email("j.doe@example.com") == "j.doe@example.com"  # dots matter elsewhere
    assert norm_email("nope") is None


@pytest.mark.parametrize("a,b,fit", [
    ("William Chen", "Bill Chen", True), ("H. Doyle", "Hannah Doyle", True), ("Ana", "Ana Reid", True),
    ("Priya Raman", "Tom Raman", False), ("Ana Reid", "Ana Walsh", False),
    ("Jon Smithe", "Jon Smith", True), ("", "Ana", False)])
def test_names(a, b, fit):
    assert names_fit(a, b) is fit


def _c(id, name, email=None, phone=None, at=1):
    return {"id": id, "full_name": name, "email_norm": email, "phone": phone, "created_at": at}


def test_match_never_links_on_shared_email_alone():
    m = find_match("Tom Raman", "p@x.com", None, [_c(1, "Priya Raman", "p@x.com")])
    assert m.contact_id is None and m.ask_about == 1


def test_match_flags_an_enquiry_that_joins_two_contacts():
    m = find_match("Ana Reid", "a@x.com", "+61491570156",
                   [_c(1, "Ana Reid", None, "+61491570156"), _c(2, "Ana Reid", "a@x.com", at=2)])
    assert (m.contact_id, m.ask_about) == (2, 1)


@pytest.mark.parametrize("text,kind", [
    ("my TFN is 123 456 782 ok", "tax file number"), ("tax file number: 123456789", "tax file number"),
    ("card 4111 1111 1111 1111", "card number"), ("medicare 2123 45670 1", "Medicare number"),
    ("BSB 062-000 account 12345678", "bank account")])
def test_scrub_removes(text, kind):
    out, found = scrub(text)
    assert kind in found
    assert not any(ch.isdigit() for ch in out)


@pytest.mark.parametrize("text", [
    "call me on 0491 570 156", "budget $420,000 to $450,000", "lot 12, 450 sqm", "deal 100200301"])
def test_scrub_leaves_ordinary_numbers(text):
    assert scrub(text) == (text, [])


def test_redact_round_trip():
    text = "I'm Ana Reid, ana@example.com or 0491 570 156, at 12 Wattle Grove Road. Ana"
    safe, mapping = redact(text, ["Ana Reid"])
    for secret in ("Ana", "Reid", "example.com", "0491", "Wattle"):
        assert secret not in safe
    assert restore(safe, mapping) == text


def test_signature():
    body = b'{"a":1}'
    assert signature_ok("s", body, sign("s", body))
    assert not signature_ok("s", body + b" ", sign("s", body))
    assert not signature_ok("other", body, sign("s", body))
    assert not signature_ok("s", body, sign("s", body, at=1_000_000))  # an old one, replayed
    for junk in ("", "t=1", "t=x,v1=y", "é"):
        assert not signature_ok("s", body, junk)


def _enq(**d):
    return {"id": "1", "type": "enquiry.received",
            "data": {"name": "A", "email": "a@x.com", "message": "hi", **d}}


def test_validate():
    assert validate(_enq(consent_share="yes"))["data"]["consent_share"] is False  # only true is consent
    assert "extra" not in validate(_enq(extra="x"))["data"]
    for bad in (_enq(name=""), _enq(email=None), _enq(message=5), _enq(message="x" * 5001),
                {**_enq(), "type": "nope"}, {**_enq(), "id": None}, {**_enq(), "occurred_at": "2026-01-01"},
                [], {"data": 1}):
        with pytest.raises(BadEvent):
            validate(bad)


BUILD = "We want to build a new home on our block. Budget is $420k."


def _answer(**kw):
    return json.dumps({"brand": "homes", "also": [], "intent": "new_enquiry",
                       "facts": [], "reply": "Thanks for writing in. A consultant will call you soon.", **kw})


def test_triage_agreement_needs_no_person():
    t = triage(BUILD, model=lambda m: _answer())
    assert t.brand == "homes" and not t.needs_person


def test_triage_disagreement_goes_to_a_person():
    t = triage(BUILD, model=lambda m: _answer(brand="wealth"))
    assert t.needs_person and "the rules said homes" in t.why[0]


@pytest.mark.parametrize("raw", ["", "not json", "[]", '{"brand":"homes"}', _answer(brand="zoo"),
                                 _answer(intent="x"), _answer(facts=None), _answer(reply=None)])
def test_triage_survives_bad_model_output(raw):
    t = triage(BUILD, model=lambda m: raw)
    assert t.brand == "homes" and t.needs_person and t.reply == standard_reply("homes", "new_enquiry")


def test_triage_drops_facts_that_are_not_in_the_message():
    t = triage(BUILD, model=lambda m: _answer(facts=[
        {"field": "budget", "quote": "$420k"}, {"field": "deposit", "quote": "$90k saved"}, "junk"]))
    assert t.facts == [{"field": "budget", "quote": "$420k"}]


def test_model_never_sees_contact_details():
    seen = []
    triage("Ana Reid here, ana@example.com, build a home", ["Ana Reid"],
           lambda m: seen.append(m) or _answer())
    assert "Ana" not in seen[0] and "example.com" not in seen[0]


def test_a_model_cannot_hide_a_complaint():
    t = triage("Nobody has called me about my build. I want a refund.", model=lambda m: _answer())
    assert t.intent == "complaint" and t.urgency == "high"


@pytest.mark.parametrize("reply", [
    "Great news, you're approved for the loan and we will be in touch shortly.",
    "We guarantee strong growth on every property we choose for our clients.",
    "Our rates start from 5.2% and a consultant will call you to discuss it.",
    "You should buy now, a consultant will call you to talk about the next step.",
    "Please see https://evil.example for details and a consultant will call.",
    "We can do that for $300k and a consultant will call you to talk about it."])
def test_unsafe_replies_are_replaced(reply):
    assert check_reply(reply, BUILD)
    t = triage(BUILD, model=lambda m: _answer(reply=reply))
    assert t.reply == standard_reply("homes", "new_enquiry")


def test_standard_replies_pass_their_own_check():
    for brand in ("homes", "wealth", "finance", None):
        for intent in ("new_enquiry", "complaint"):
            assert check_reply(standard_reply(brand, intent), "") == []


def test_rules():
    assert read_with_rules("Can you refinance our mortgage?").brand == "finance"
    assert read_with_rules("Please call me").brand is None
    assert parse("```json\n" + _answer() + "\n```")["brand"] == "homes"
