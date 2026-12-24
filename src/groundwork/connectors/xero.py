import threading
import time

from .base import Client, Permanent

TOKEN_URL = "https://identity.xero.com/connect/token"


class Xero(Client):
    """Creates DRAFT invoices only. Approving and sending one stays inside Xero.

    Signs in as a Xero "custom connection": a client id and secret tied to one organisation.
    Tokens last 30 minutes, so we fetch one when needed and again shortly before it ends.
    """

    name = "xero"
    base_url = "https://api.xero.com"

    def __init__(self, client_id: str, client_secret: str, transport=None):
        super().__init__({"Accept": "application/json"}, transport)
        self._login = (client_id, client_secret)
        self._token, self._ends = "", 0.0
        self._lock = threading.Lock()

    def _bearer(self) -> str:
        with self._lock:
            if time.monotonic() >= self._ends:
                d = super().request("POST", TOKEN_URL, auth=self._login, data={
                    "grant_type": "client_credentials", "scope": "accounting.transactions"}).json()
                self._token = d["access_token"]
                self._ends = time.monotonic() + d["expires_in"] - 60
            return self._token

    def request(self, method, path, headers=None, **kw):
        return super().request(method, path, headers={
            **(headers or {}), "Authorization": f"Bearer {self._bearer()}"}, **kw)

    def draft_invoice(self, number: str, contact: str, description: str, cents: int, key: str) -> str:
        # Xero only remembers idempotency keys for a short time, so look first as well.
        found = self.request("GET", "/api.xro/2.0/Invoices", params={"InvoiceNumbers": number}).json()
        if found["Invoices"]:
            return found["Invoices"][0]["InvoiceID"]
        d = self.request("POST", "/api.xro/2.0/Invoices", headers={"Idempotency-Key": key}, json={
            "Type": "ACCREC", "Status": "DRAFT", "InvoiceNumber": number,
            "Contact": {"Name": contact},
            "LineItems": [{"Description": description, "Quantity": 1,
                           "UnitAmount": f"{cents // 100}.{cents % 100:02d}"}]}).json()
        if not d.get("Invoices"):
            raise Permanent("xero: invoice rejected")
        return d["Invoices"][0]["InvoiceID"]

    def list_all(self) -> list[dict]:
        out, page = [], 1
        while True:
            rows = self.request("GET", "/api.xro/2.0/Invoices",
                                params={"page": page, "pageSize": 100}).json()["Invoices"]
            out += [{"external_id": x["InvoiceID"], "local_id": x["InvoiceNumber"], "fields": x}
                    for x in rows if x["InvoiceNumber"].startswith("GW-")]
            if len(rows) < 100:
                return out
            page += 1
