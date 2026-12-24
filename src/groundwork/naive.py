"""The comparison: the same job done the way a first automation is usually built.

One flow, run once per webhook: find or create the contact, create the board item, or set
the deal's status. `tries` is the "retry on fail" setting most workflow tools offer on each
step. It normalises emails and looks contacts up first, so it is a fair attempt, not a
strawman. What it lacks is a memory of what it has already done.
"""

import json

from .connectors import Permanent, Transient
from .connectors.monday import CHANGE, CREATE, FIND


class Naive:
    def __init__(self, connectors: dict, tries: int):
        self.hub, self.monday, self.tries = connectors["hubspot"], connectors["monday"], tries

    def _step(self, f):
        for i in range(self.tries):
            try:
                return f()
            except Transient:
                if i == self.tries - 1:
                    raise

    def handle(self, event: dict, brand: str) -> bool:
        """False if the run failed. By then the sender has had its 200 and will not resend."""
        d = event["data"]
        try:
            if event["type"] == "enquiry.received":
                email = d["email"].strip().lower()
                hit = self._step(lambda: self.hub.request(
                    "POST", "/crm/v3/objects/contacts/search", json={"filterGroups": [{"filters": [
                        {"propertyName": "email", "operator": "EQ", "value": email}]}]}).json())
                if not hit["results"]:
                    try:
                        self._step(lambda: self.hub.request("POST", "/crm/v3/objects/contacts", json={
                            "properties": {"email": email, "firstname": d["name"], "phone": d["phone"]}}))
                    except Permanent:
                        pass  # HubSpot says the email is taken: an earlier try did work
                self._create(brand, event["id"], d["name"], {"intent": "new_enquiry"})
            else:
                cols = {"milestone": d["milestone"], "brand": d["brand"]}
                found = self._step(lambda: self.monday._gql(
                    "Find", FIND, board=self.monday.boards["deals"], key=d["deal_ref"]))
                items = found["items_page_by_column_values"]["items"]
                if items:
                    self._step(lambda: self.monday._gql(
                        "Change", CHANGE, board=self.monday.boards["deals"], item=items[0]["id"],
                        cols=json.dumps(cols)))
                else:
                    self._create("deals", d["deal_ref"], d["deal_ref"], cols)
            return True
        except (Transient, Permanent):
            return False

    def _create(self, board, key, name, cols):
        self._step(lambda: self.monday._gql(
            "Create", CREATE, board=self.monday.boards[board], name=name,
            cols=json.dumps({"groundwork_id": key, **cols})))
