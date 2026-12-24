"""Sample data for `groundwork demo`. Every person here is made up."""

from datetime import UTC, datetime, timedelta

from .intake import accept
from .reconcile import reconcile
from .worker import Worker

_E = [  # name, email, phone, consent, message
    ("Hannah Doyle", "hannah.doyle@example.com", "0491 570 006", True,
     "Hi, we've just bought a block in Tarneit and want to build a four bedroom house. Budget is around "
     "$420k for the build. We will also need a construction loan, can you help with both?"),
    ("Marcus Webb", "marcus.webb@example.com", "0491 570 156", False,
     "I'm looking at buying an investment property in Queensland for the rental yield. I have about "
     "$90k in equity to use and would like to move in the next six months."),
    ("Priya Raman", "priya.raman@example.com", "0491 570 157", True,
     "Our fixed rate ends in March and we want to refinance the mortgage. My TFN is 123 456 782 if you "
     "need it. Please call after 4pm."),
    ("H. Doyle", "Hannah.Doyle@example.com", "+61 491 570 006", True,
     "Following up on our new home. Do you have floor plans that suit a 12.5m wide block?"),
    ("Tom Raman", "priya.raman@example.com", None, False,
     "My wife and I want to know what we could borrow for a first investment property."),
    ("Greg Sallis", "greg.sallis@example.com", "0491 570 158", False,
     "This is the third time I've written. Nobody has called me about the slab on my build. Unacceptable."),
    ("Rank Boosters", "sales@rankboosters.example", None, False,
     "We can get your website to page one of Google with our SEO and backlinks package. Click here."),
    ("Lena Ortiz", "lena.ortiz@example.com", "0491 570 159", False, "Can someone call me please?"),
    ("Sam Whitlock", "sam.whitlock@example.com", "0491 570 110", True,
     "Looking to use my SMSF to buy an investment property, ideally with good capital growth."),
    ("Yuki Tanaka", "yuki.tanaka@example.com", "0491 570 313", False,
     "I need pre-approval this week, the auction is on Saturday. Deposit of $140,000 is ready."),
]


def seed(pool, connectors, sim) -> None:
    now = datetime.now(UTC)
    w = Worker(pool, connectors, base_delay=0.01)  # rules only, so the demo starts quickly
    for i, (name, email, phone, consent, message) in enumerate(_E):
        e = {"id": f"demo-{i}", "type": "enquiry.received",
             "occurred_at": (now - timedelta(hours=20 - i)).isoformat(),
             "data": {"name": name, "email": email, "phone": phone, "message": message,
                      "consent_share": consent}}
        accept(pool, "website", e)
        if i % 4 == 0:
            accept(pool, "website", e)  # senders do repeat themselves
        w.drain()
    _milestone(pool, now, "SW-1187", "sam.whitlock@example.com", "wealth", "settled", 440000, 3)
    # An older webhook turning up late. It must not move the deal backwards.
    _milestone(pool, now, "SW-1187", "sam.whitlock@example.com", "wealth", "finance_approved", None, 9)
    w.drain()
    # Someone deletes a board item by hand, and the next check notices and sends it again.
    item = next(i for i in sim.items.values() if i["board"] == "wealth")
    del sim.items[item["id"]]
    with pool.connection() as c:
        c.execute("update jobs set finished_at = finished_at - interval '1 minute' where status='done'")
    reconcile(pool, connectors)
    w.drain()
    # Monday's token stops working for a moment, leaving one failure for an admin to retry.
    sim.locked_out.add("api.monday.com")
    _milestone(pool, now, "HD-2041", "hannah.doyle@example.com", "homes", "contract_signed", None, 5)
    w.drain()
    sim.locked_out.clear()


def _milestone(pool, now, ref, email, brand, stage, fee, hours_ago) -> None:
    accept(pool, "crm", {"id": f"{ref}-{stage}", "type": "deal.milestone",
                         "occurred_at": (now - timedelta(hours=hours_ago)).isoformat(),
                         "data": {"deal_ref": ref, "email": email, "brand": brand,
                                  "milestone": stage, "fee_cents": fee}})
