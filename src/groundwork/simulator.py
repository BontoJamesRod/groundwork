"""Stand-ins for HubSpot, Monday, Xero and a mail service, with faults on demand.

They answer the same URLs and shapes the connectors use, and keep the behaviour that
matters here: HubSpot rejects a repeated email, Monday happily creates duplicates, and
Xero and mail honour idempotency keys. They are not full copies of those products.
"""

import json
import random
import threading
from collections import Counter

import httpx


class Simulator:
    def __init__(self, seed: int = 0, fail_before: float = 0, fail_after: float = 0,
                 rate_limit: float = 0):
        """fail_before: chance a call errors without taking effect.
        fail_after:  chance it takes effect but the reply is lost (a timeout).
        rate_limit:  chance of a 429."""
        self.rng = random.Random(seed)
        self.fail_before, self.fail_after, self.rate_limit = fail_before, fail_after, rate_limit
        self.contacts: dict[str, dict] = {}
        self.items: dict[str, dict] = {}
        self.invoices: dict[str, dict] = {}
        self.emails: dict[str, dict] = {}
        self.faults = Counter()
        self.xero_token = None  # only the newest one works
        self.locked_out: set[str] = set()  # hosts that answer 401, as after a token expires
        self._keys: dict[str, dict] = {}
        self._next = 1000
        self._lock = threading.RLock()

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def calm(self):
        """Stop injecting faults."""
        self.fail_before = self.fail_after = self.rate_limit = 0

    def _id(self) -> str:
        self._next += 1
        return str(self._next)

    def _handle(self, req: httpx.Request) -> httpx.Response:
        with self._lock:
            if req.url.host in self.locked_out:
                return httpx.Response(401)
            roll = self.rng.random()
            if roll < self.rate_limit:
                self.faults["rate limited (429)"] += 1
                return httpx.Response(429, headers={"Retry-After": "0"})
            if roll < self.rate_limit + self.fail_before:
                self.faults["server error (503)"] += 1
                return httpx.Response(503)
            route = {"api.hubapi.com": self._hubspot, "api.monday.com": self._monday,
                     "api.xero.com": self._xero,
                     "identity.xero.com": self._xero_login, "api.resend.com": self._mail}[req.url.host]
            is_json = "json" in req.headers.get("Content-Type", "")
            body = json.loads(req.content) if is_json else {}
            res = route(req, body)
            if self.rng.random() < self.fail_after:
                self.faults["reply lost (timeout)"] += 1
                raise httpx.ReadTimeout("simulated", request=req)
            return res

    # HubSpot
    def _hubspot(self, req, body):
        path = req.url.path.removeprefix("/crm/v3/objects/contacts")
        if req.method == "GET":
            rows = sorted(self.contacts.values(), key=lambda x: int(x["id"]))
            start = int(req.url.params.get("after", 0))
            limit = int(req.url.params.get("limit", 10))
            out = {"results": rows[start:start + limit]}
            if start + limit < len(rows):
                out["paging"] = {"next": {"after": str(start + limit)}}
            return httpx.Response(200, json=out)
        if path == "/search":
            f = body["filterGroups"][0]["filters"][0]
            hits = [c for c in self.contacts.values()
                    if (c["properties"].get(f["propertyName"]) or "").lower() == f["value"].lower()]
            return httpx.Response(200, json={"total": len(hits), "results": hits})
        if path == "/batch/upsert":
            x = body["inputs"][0]
            old = next((c for c in self.contacts.values()
                        if c["properties"].get(x["idProperty"]) == x["id"]), None)
            return self._save_contact(old, x["properties"], wrap=True)
        return self._save_contact(None, body["properties"])

    def _save_contact(self, old, props, wrap=False):
        email = (props.get("email") or "").lower()
        if email and any((c["properties"].get("email") or "").lower() == email
                         for c in self.contacts.values() if c is not old):
            return httpx.Response(409, json={"category": "CONFLICT"})
        if old:
            old["properties"].update(props)
            c = old
        else:
            c = {"id": self._id(), "properties": dict(props)}
            self.contacts[c["id"]] = c
        return httpx.Response(200, json={"results": [c]} if wrap else c)

    # Monday
    def _monday(self, req, body):
        v = body["variables"]
        op = body["operationName"]
        if op == "Find":
            hits = [i for i in self.items.values()
                    if i["board"] == v["board"] and i["cols"].get("groundwork_id") == v["key"]]
            data = {"items_page_by_column_values": {"items": [{"id": i["id"]} for i in hits]}}
        elif op == "Create":
            i = {"id": self._id(), "board": v["board"], "name": v["name"], "cols": json.loads(v["cols"])}
            self.items[i["id"]] = i
            data = {"create_item": {"id": i["id"]}}
        elif op == "Change":
            if v["item"] not in self.items:
                return httpx.Response(200, json={"errors": [
                    {"extensions": {"code": "ResourceNotFoundException"}}]})
            self.items[v["item"]]["cols"].update(json.loads(v["cols"]))
            data = {"change_multiple_column_values": {"id": v["item"]}}
        else:
            rows = [i for i in self.items.values() if i["board"] in v["board"]]
            start = int(v["cursor"] or 0)
            page = [{"id": i["id"], "name": i["name"],
                     "column_values": [{"id": k, "text": t} for k, t in i["cols"].items()]}
                    for i in rows[start:start + 100]]
            cursor = str(start + 100) if start + 100 < len(rows) else None
            data = {"boards": [{"items_page": {"cursor": cursor, "items": page}}]}
        return httpx.Response(200, json={"data": data})

    # Xero
    def _xero_login(self, req, body):
        self.xero_token = f"token-{self._id()}"
        return httpx.Response(200, json={"access_token": self.xero_token, "expires_in": 1800})

    def _xero(self, req, body):
        if req.headers.get("Authorization") != f"Bearer {self.xero_token}":
            return httpx.Response(401)
        if req.method == "GET":
            rows = list(self.invoices.values())
            if n := req.url.params.get("InvoiceNumbers"):
                rows = [x for x in rows if x["InvoiceNumber"] == n]
            else:
                page, size = int(req.url.params["page"]), int(req.url.params["pageSize"])
                rows = rows[(page - 1) * size:page * size]
            return httpx.Response(200, json={"Invoices": rows})
        key = req.headers.get("Idempotency-Key")
        if key and key in self._keys:
            return httpx.Response(200, json=self._keys[key])
        inv = {"InvoiceID": self._id(), **body}
        self.invoices[inv["InvoiceID"]] = inv
        out = {"Invoices": [inv]}
        if key:
            self._keys[key] = out
        return httpx.Response(200, json=out)

    # Mail
    def _mail(self, req, body):
        key = req.headers.get("Idempotency-Key")
        if key and key in self._keys:
            return httpx.Response(200, json=self._keys[key])
        out = {"id": self._id()}
        self.emails[out["id"]] = body
        if key:
            self._keys[key] = out
        return httpx.Response(200, json=out)
