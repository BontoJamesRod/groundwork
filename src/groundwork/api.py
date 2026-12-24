"""The HTTP side: webhooks in, and a dashboard for the people who make the decisions."""

import hashlib
import hmac
import json
import logging
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .approvals import Conflict, NotAllowed, decide, may_decide
from .impact import impact
from .intake import BadEvent, accept, signature_ok
from .pii import mask_email, mask_phone
from .queue import replay
from .reconcile import reconcile
from .worker import audit

ROOT = Path(__file__).resolve().parents[2]
MAX_BODY = 64 * 1024
STUCK_AFTER = 900  # seconds a ready job may wait before we call ourselves unhealthy
log = logging.getLogger("groundwork")


class Decision(BaseModel):
    approve: bool
    reply: str | None = Field(None, max_length=2000)
    brand: str | None = None


def create_app(settings, pool, connectors, worker=None) -> FastAPI:
    stop = threading.Event()

    @asynccontextmanager
    async def life(_):
        t = None
        if worker:
            t = threading.Thread(target=worker.run_forever, args=(stop,), daemon=True)
            t.start()
        yield
        stop.set()
        if t:
            t.join(timeout=10)

    app = FastAPI(title="Groundwork", lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)
    tokens = {hashlib.sha256(t.encode()).digest(): u for t, u in settings.users.items()}

    def user(authorization: str = Header("")) -> dict:
        given = hashlib.sha256(authorization.removeprefix("Bearer ").encode()).digest()
        for digest, u in tokens.items():
            if hmac.compare_digest(digest, given):
                return u
        raise HTTPException(401, "sign in first")

    def admin(u: dict = Depends(user)) -> dict:
        if u["role"] != "admin":
            raise HTTPException(403, "only an admin can do this")
        return u

    @app.post("/hooks/{source}", status_code=202)
    async def hook(source: str, request: Request, x_groundwork_signature: str = Header("")):
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                raise HTTPException(413, "too large")
        if not signature_ok(settings.webhook_secret, body, x_groundwork_signature):
            raise HTTPException(401, "bad signature")
        if len(source) > 40:
            raise HTTPException(422, "source name too long")
        try:
            from starlette.concurrency import run_in_threadpool
            return await run_in_threadpool(accept, pool, source, json.loads(body))
        except BadEvent as e:
            raise HTTPException(422, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, "body is not valid JSON") from e

    @app.get("/healthz")
    def health():
        with pool.connection() as c:
            r = c.execute(
                """select coalesce(extract(epoch from now() - min(run_after)), 0)::int waiting
                   from jobs where status='queued' and run_after <= now()""").fetchone()
        if r["waiting"] > STUCK_AFTER:
            raise HTTPException(503, f"a job has been waiting {r['waiting']} seconds")
        return {"ok": True}

    @app.get("/api/me")
    def me(u: dict = Depends(user)):
        return {**u, "simulated": settings.simulate}

    @app.get("/api/overview")
    def overview(u: dict = Depends(user)):
        with pool.connection() as c:
            jobs = {r["status"]: r["n"] for r in
                    c.execute("select status, count(*) n from jobs group by 1")}
            brands = c.execute("""select coalesce(brand,'undecided') brand, count(*) n from enquiries
                                  where intent<>'spam' group by 1 order by 1""").fetchall()
            last = c.execute("select id, started_at, checked, jsonb_array_length(findings) found "
                             "from reconcile_runs order by id desc limit 1").fetchone()
            waiting = [a for a in c.execute("select kind, brand from approvals where status='pending'")
                       if may_decide(u, a)]
            return {"jobs": jobs, "brands": brands, "last_check": last,
                    "waiting_for_you": len(waiting), "impact": impact(c)}

    @app.get("/api/enquiries")
    def enquiries(u: dict = Depends(user)):
        with pool.connection() as c:
            rows = c.execute(
                """select e.id, e.brand, e.intent, e.urgency, e.message, e.triage, e.created_at,
                          e.consent_share, k.full_name, k.email, k.phone, k.on_hold
                   from enquiries e join contacts k on k.id=e.contact_id
                   where %s or e.brand=%s order by e.created_at desc limit 200""",
                (u["role"] in ("admin", "accounts"), u["role"])).fetchall()
        if u["role"] == "accounts":  # raises invoices, so does not need to know who enquired
            for r in rows:
                r.update(message="", email=mask_email(r["email"]), phone=mask_phone(r["phone"]),
                         full_name=r["full_name"].split()[0], triage={"why": [], "facts": []})
        return rows

    @app.get("/api/approvals")
    def approvals(u: dict = Depends(user)):
        with pool.connection() as c:
            rows = [a for a in c.execute(
                "select * from approvals where status='pending' order by created_at limit 200").fetchall()
                if may_decide(u, a)]
            for a in rows:
                s = a["subject"]
                if "enquiry_id" in s:
                    a["enquiry"] = c.execute(
                        """select e.message, e.brand, e.intent, e.urgency, k.full_name, k.email
                           from enquiries e join contacts k on k.id=e.contact_id where e.id=%s""",
                        (s["enquiry_id"],)).fetchone()
                if a["kind"] == "merge_contacts":
                    a["people"] = [c.execute(
                        "select full_name, email, phone, state, created_at from contacts where id=%s",
                        (s[k],)).fetchone() for k in ("keep", "other")]
        return rows

    @app.post("/api/approvals/{approval_id}")
    def decide_one(approval_id: uuid.UUID, d: Decision, u: dict = Depends(user)):
        changes = {k: v for k, v in (("reply", d.reply), ("brand", d.brand)) if v is not None}
        try:
            a = decide(pool, str(approval_id), d.approve, u, changes)
        except NotAllowed as e:
            raise HTTPException(404, "not found") from e
        except Conflict as e:
            raise HTTPException(409, str(e)) from e
        return {"status": a["status"]}

    @app.get("/api/failures")
    def failures(_: dict = Depends(admin)):
        with pool.connection() as c:
            return c.execute("""select id, kind, key, attempts, last_error, created_at, finished_at
                                from jobs where status='dead' order by id desc limit 200""").fetchall()

    @app.post("/api/failures/{job_id}/replay")
    def replay_one(job_id: int, u: dict = Depends(admin)):
        with pool.connection() as c:
            if not replay(c, job_id):
                raise HTTPException(409, "this job is not waiting to be retried")
            audit(c, u["name"], "job.replayed", str(job_id))
        return {"status": "queued"}

    @app.get("/api/checks")
    def checks(_: dict = Depends(admin)):
        with pool.connection() as c:
            return c.execute("select * from reconcile_runs order by id desc limit 20").fetchall()

    @app.post("/api/checks")
    def run_check(_: dict = Depends(admin)):
        return reconcile(pool, connectors)

    @app.get("/api/digest")
    def digest(_: dict = Depends(admin)):
        """A summary for the n8n morning message. Counts only, so no customer details leave."""
        with pool.connection() as c:
            pending = c.execute("""select kind, count(*) n from approvals where status='pending'
                                   group by 1 order by 1""").fetchall()
            dead = c.execute("select count(*) n from jobs where status='dead'").fetchone()["n"]
            new = c.execute("""select coalesce(brand,'undecided') brand, count(*) n from enquiries
                               where created_at > now() - interval '1 day' and intent<>'spam'
                               group by 1 order by 1""").fetchall()
        return {"new_enquiries": new, "waiting_approvals": pending, "failed_jobs": dead,
                "needs_attention": bool(pending or dead)}

    @app.get("/api/reports")
    def reports(_: dict = Depends(user)):
        out = {}
        for name in ("reliability", "triage"):
            f = ROOT / "reports" / f"{name}.json"
            out[name] = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
        return out

    dist = ROOT / "web" / "dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True))
    return app
