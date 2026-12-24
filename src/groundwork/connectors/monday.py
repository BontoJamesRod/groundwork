import json

from .base import Client, Permanent, Transient

FIND = """query Find($board: ID!, $key: String!) {
  items_page_by_column_values(board_id: $board, limit: 5,
    columns: [{column_id: "groundwork_id", column_values: [$key]}]) { items { id } } }"""
CREATE = """mutation Create($board: ID!, $name: String!, $cols: JSON!) {
  create_item(board_id: $board, item_name: $name, column_values: $cols) { id } }"""
CHANGE = """mutation Change($board: ID!, $item: ID!, $cols: JSON!) {
  change_multiple_column_values(board_id: $board, item_id: $item, column_values: $cols) { id } }"""
LIST = """query List($board: [ID!], $cursor: String) {
  boards(ids: $board) { items_page(limit: 100, cursor: $cursor) {
    cursor items { id name column_values { id text } } } } }"""


class Monday(Client):
    """Each board needs a text column with the id `groundwork_id`."""

    name = "monday"
    base_url = "https://api.monday.com"

    def __init__(self, token: str, boards: dict, transport=None):
        super().__init__({"Authorization": token, "API-Version": "2025-04"}, transport)
        self.boards = boards

    def _gql(self, op: str, query: str, **variables) -> dict:
        d = self.request("POST", "/v2", json={
            "operationName": op, "query": query, "variables": variables}).json()
        # Monday reports most errors inside a 200 response.
        if d.get("errors"):
            codes = {(e.get("extensions") or {}).get("code", "") for e in d["errors"]}
            limited = any("limit" in c.lower() or "complexity" in c.lower() for c in codes)
            raise (Transient if limited else Permanent)(f"monday: {', '.join(sorted(codes)) or 'error'}")
        return d["data"]

    def upsert(self, board: str, key: str, name: str, cols: dict) -> str:
        board_id = self.boards[board]
        cols = json.dumps({"groundwork_id": key, **cols})
        found = self._gql("Find", FIND, board=board_id, key=key)
        items = found["items_page_by_column_values"]["items"]
        if items:
            self._gql("Change", CHANGE, board=board_id, item=items[0]["id"], cols=cols)
            return items[0]["id"]
        return self._gql("Create", CREATE, board=board_id, name=name, cols=cols)["create_item"]["id"]

    def list_all(self, board: str) -> list[dict]:
        out, cursor = [], None
        while True:
            boards = self._gql("List", LIST, board=[self.boards[board]], cursor=cursor)["boards"]
            if not boards:
                raise Permanent(f"monday: board for {board} not found")
            page = boards[0]["items_page"]
            for it in page["items"]:
                cols = {c["id"]: c["text"] for c in it["column_values"]}
                out.append({"external_id": it["id"], "local_id": cols.get("groundwork_id"), "fields": cols})
            cursor = page["cursor"]
            if not cursor:
                return out
