from .base import Client


class Mail(Client):
    """Resend's API. Any provider that accepts an idempotency key would do."""

    name = "mail"
    base_url = "https://api.resend.com"

    def __init__(self, token: str, sender: str, transport=None):
        super().__init__({"Authorization": f"Bearer {token}"}, transport)
        self.sender = sender

    def send(self, to: str, subject: str, text: str, key: str) -> str:
        r = self.request("POST", "/emails", headers={"Idempotency-Key": key}, json={
            "from": self.sender, "to": [to], "subject": subject, "text": text})
        return r.json()["id"]
