import json

import pytest
from fastapi.testclient import TestClient

from groundwork.api import create_app
from groundwork.config import DEMO_SECRET, DEMO_USERS, Settings
from groundwork.intake import sign


@pytest.fixture
def api(kit):
    s = Settings(simulate=True, webhook_secret=DEMO_SECRET, users=DEMO_USERS)
    kit.http = TestClient(create_app(s, kit.pool, kit.conn))
    return kit


def _as(who):
    return {"Authorization": f"Bearer demo-{who}"}


def _hook(api, body, secret=DEMO_SECRET):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return api.http.post("/hooks/web", content=raw, headers={"X-Groundwork-Signature": sign(secret, raw)})


EVENT = {"id": "1", "type": "enquiry.received",
         "data": {"name": "Ana Reid", "email": "ana@example.com", "message": "Refinance my mortgage"}}


def test_webhook(api):
    assert _hook(api, EVENT).json() == {"accepted": True, "duplicate": False}
    assert _hook(api, EVENT).json()["duplicate"] is True
    assert _hook(api, EVENT, "wrong-secret").status_code == 401
    assert _hook(api, b"{nope").status_code == 400
    assert _hook(api, {**EVENT, "type": "?"}).status_code == 422
    assert _hook(api, b"x" * 70_000).status_code == 413
    assert api.http.post("/hooks/web", json=EVENT).status_code == 401


def test_everything_needs_a_sign_in(api):
    for path in ("me", "overview", "enquiries", "approvals", "failures", "checks", "digest", "reports"):
        assert api.http.get(f"/api/{path}").status_code == 401
        assert api.http.get(f"/api/{path}", headers={"Authorization": "Bearer x"}).status_code == 401
        assert api.http.get(f"/api/{path}", headers=_as("admin")).status_code == 200


def test_roles_see_only_their_own(api):
    _hook(api, EVENT)
    api.worker.drain()
    seen = {who: api.http.get("/api/enquiries", headers=_as(who)).json()
            for who in ("admin", "finance", "homes", "accounts")}
    assert [len(v) for v in seen.values()] == [1, 1, 0, 1]
    assert seen["finance"][0]["email"] == "ana@example.com"
    assert "ana@" not in json.dumps(seen["accounts"]) and "mortgage" not in json.dumps(seen["accounts"])
    assert api.http.get("/api/failures", headers=_as("homes")).status_code == 403
    assert api.http.post("/api/checks", headers=_as("finance")).status_code == 403


def test_decide_over_http(api):
    _hook(api, EVENT)
    api.worker.drain()
    [a] = api.http.get("/api/approvals", headers=_as("finance")).json()
    url = f"/api/approvals/{a['id']}"
    assert api.http.get("/api/approvals", headers=_as("homes")).json() == []
    assert api.http.post(url, json={"approve": True}, headers=_as("homes")).status_code == 404
    assert api.http.post(url, json={"approve": True}, headers=_as("finance")).status_code == 200
    assert api.http.post(url, json={"approve": True}, headers=_as("finance")).status_code == 409


def test_digest_holds_no_customer_details(api):
    _hook(api, EVENT)
    api.worker.drain()
    text = api.http.get("/api/digest", headers=_as("admin")).text
    assert "Ana" not in text and "example.com" not in text


def test_real_deployments_refuse_demo_settings():
    s = Settings(webhook_secret="short", users=DEMO_USERS)
    text = " ".join(s.problems())
    for word in ("WEBHOOK_SECRET", "shorter than 24", "hubspot_token", "MONDAY_BOARDS"):
        assert word in text
    assert Settings(simulate=True, webhook_secret=DEMO_SECRET, users=DEMO_USERS).problems() == []
