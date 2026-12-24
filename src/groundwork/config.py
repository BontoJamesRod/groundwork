"""Settings, read from the environment. See .env.example for what each one does."""

import json
import os
from dataclasses import dataclass, field

BRANDS = ("homes", "wealth", "finance")
ROLES = (*BRANDS, "accounts", "admin")

# Only used with SIMULATE=1. `groundwork serve` refuses to start on these otherwise.
DEMO_USERS = {
    "demo-admin": {"name": "Alex (admin)", "role": "admin"},
    "demo-homes": {"name": "Hana (Homes)", "role": "homes"},
    "demo-finance": {"name": "Finn (Finance)", "role": "finance"},
    "demo-accounts": {"name": "Ash (Accounts)", "role": "accounts"},
}
DEMO_SECRET = "demo-webhook-secret"


@dataclass
class Settings:
    database_url: str = ""
    webhook_secret: str = ""
    users: dict = field(default_factory=dict)  # token -> {"name", "role"}
    simulate: bool = False
    hubspot_token: str = ""
    monday_token: str = ""
    monday_boards: dict = field(default_factory=dict)  # brand -> board id, plus "deals"
    xero_client_id: str = ""
    xero_client_secret: str = ""
    mail_token: str = ""
    mail_from: str = ""
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ.get
        s = cls(
            database_url=e("DATABASE_URL", ""),
            webhook_secret=e("WEBHOOK_SECRET", ""),
            users=json.loads(e("DASHBOARD_USERS") or "{}"),
            simulate=e("SIMULATE", "") == "1",
            hubspot_token=e("HUBSPOT_TOKEN", ""),
            monday_token=e("MONDAY_TOKEN", ""),
            monday_boards=json.loads(e("MONDAY_BOARDS") or "{}"),
            xero_client_id=e("XERO_CLIENT_ID", ""),
            xero_client_secret=e("XERO_CLIENT_SECRET", ""),
            mail_token=e("MAIL_TOKEN", ""),
            mail_from=e("MAIL_FROM", ""),
            llm_base_url=e("LLM_BASE_URL", ""),
            llm_model=e("LLM_MODEL", ""),
            llm_api_key=e("LLM_API_KEY", ""),
        )
        if s.simulate:
            s.webhook_secret = s.webhook_secret or DEMO_SECRET
            s.users = s.users or DEMO_USERS
            s.monday_boards = s.monday_boards or {b: b for b in (*BRANDS, "deals")}
        return s

    def problems(self) -> list[str]:
        """Everything that would make a real deployment unsafe or broken."""
        out = []
        if len(self.webhook_secret) < 16:
            out.append("WEBHOOK_SECRET must be at least 16 characters")
        if not self.users:
            out.append("DASHBOARD_USERS is empty, so nobody could sign in")
        for token, user in self.users.items():
            if user.get("role") not in ROLES:
                out.append(f"unknown role {user.get('role')!r} in DASHBOARD_USERS")
            if not self.simulate and len(token) < 24:
                out.append(f"the token for {user.get('name')} is shorter than 24 characters")
        if not self.simulate:
            for name in ("hubspot_token", "monday_token", "xero_client_id", "xero_client_secret",
                         "mail_token", "mail_from", "database_url"):
                if not getattr(self, name):
                    out.append(f"{name} is not set (or set SIMULATE=1)")
            missing = {*BRANDS, "deals"} - set(self.monday_boards)
            if missing:
                out.append(f"MONDAY_BOARDS has no board for: {', '.join(sorted(missing))}")
        return out
