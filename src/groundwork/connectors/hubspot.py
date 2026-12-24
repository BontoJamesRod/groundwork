from .base import Client, Permanent

PROPS = ("groundwork_id", "email", "phone", "firstname", "lastname", "state")


class HubSpot(Client):
    """Needs a custom contact property `groundwork_id` with "unique value" turned on."""

    name = "hubspot"
    base_url = "https://api.hubapi.com"

    def __init__(self, token: str, transport=None):
        super().__init__({"Authorization": f"Bearer {token}"}, transport)

    def upsert(self, local_id: str, props: dict) -> str:
        r = self.request("POST", "/crm/v3/objects/contacts/batch/upsert", json={"inputs": [
            {"idProperty": "groundwork_id", "id": local_id,
             "properties": {"groundwork_id": local_id, **props}}]})
        results = r.json().get("results", [])
        if r.status_code == 207 or not results:
            raise Permanent("hubspot: contact rejected")
        return results[0]["id"]

    def list_all(self) -> list[dict]:
        out, after = [], None
        while True:
            params = {"limit": 100, "properties": ",".join(PROPS)}
            if after:
                params["after"] = after
            d = self.request("GET", "/crm/v3/objects/contacts", params=params).json()
            out += [{"external_id": x["id"], "local_id": x["properties"].get("groundwork_id"),
                     "fields": x["properties"]} for x in d["results"]]
            after = d.get("paging", {}).get("next", {}).get("after")
            if not after:
                return out
