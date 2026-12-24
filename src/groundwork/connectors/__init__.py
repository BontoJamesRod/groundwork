"""Clients for the outside systems.

Each one can answer "did my last attempt actually work?", because a timeout does not say.
That is what makes retrying safe:

  HubSpot  upsert on our own id, so a repeat updates the same contact
  Monday   look the item up by our id before creating it
  Xero     look the invoice up by its number, and send an Idempotency-Key
  Mail     send an Idempotency-Key
"""

from .base import Permanent, Transient
from .hubspot import HubSpot
from .mail import Mail
from .monday import Monday
from .xero import Xero

__all__ = ["HubSpot", "Mail", "Monday", "Permanent", "Transient", "Xero", "connect"]


def connect(settings, transport=None) -> dict:
    """transport: pass a simulator's transport to run without any real accounts."""
    return {
        "hubspot": HubSpot(settings.hubspot_token, transport),
        "monday": Monday(settings.monday_token, settings.monday_boards, transport),
        "xero": Xero(settings.xero_client_id, settings.xero_client_secret, transport),
        "mail": Mail(settings.mail_token, settings.mail_from, transport),
    }
