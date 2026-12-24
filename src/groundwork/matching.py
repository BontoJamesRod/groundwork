"""Decide whether an incoming person is someone we already know.

The rule is deliberately cautious. Sharing an email or phone is not enough on its own,
because couples and families share both. If the name fits too, link automatically. If it
does not, a person decides.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

_NICKNAMES = [
    {"william", "will", "bill", "billy", "liam"}, {"robert", "rob", "bob", "bobby"},
    {"elizabeth", "liz", "beth", "lizzie", "eliza"}, {"michael", "mike", "mick", "mitch"},
    {"james", "jim", "jimmy", "jamie"}, {"katherine", "catherine", "kate", "kathy", "cathy", "katie"},
    {"margaret", "maggie", "meg", "peggy"}, {"richard", "rick", "dick", "richie"},
    {"christopher", "chris"}, {"christine", "chris", "chrissy"}, {"alexander", "alex"},
    {"alexandra", "alex", "lexi"}, {"nicholas", "nick"}, {"samantha", "sam"}, {"samuel", "sam"},
    {"daniel", "dan", "danny"}, {"matthew", "matt"}, {"anthony", "tony"}, {"andrew", "andy", "drew"},
    {"jennifer", "jen", "jenny"}, {"joseph", "joe"}, {"thomas", "tom"}, {"stephen", "steven", "steve"},
    {"benjamin", "ben"}, {"timothy", "tim"}, {"gregory", "greg"}, {"susan", "sue"},
]


def norm_email(e: str | None) -> str | None:
    """For matching only. We always keep and send the address as it was typed."""
    e = (e or "").strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e):
        return None
    user, host = e.split("@")
    user = user.split("+")[0]
    if host in ("gmail.com", "googlemail.com"):
        user, host = user.replace(".", ""), "gmail.com"
    return f"{user}@{host}"


def norm_phone(p: str | None) -> str | None:
    """Australian numbers to +61 form, so 0491 570 156 and +61 491 570 156 are equal."""
    d = re.sub(r"\D", "", p or "")
    if d.startswith("0061"):
        d = d[4:]
    elif d.startswith("61") and len(d) in (11, 12):
        d = d[2:]
    d = d.removeprefix("0")
    return f"+61{d}" if len(d) == 9 and d[0] in "23478" else None


def _same_first(a: str, b: str) -> bool:
    if a == b or (min(len(a), len(b)) == 1 and a[0] == b[0]):
        return True
    if any(a in s and b in s for s in _NICKNAMES):
        return True
    return min(len(a), len(b)) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.85


def names_fit(a: str, b: str) -> bool:
    ta, tb = (re.sub(r"[^\w\s]", "", n.lower().replace("-", " ")).split() for n in (a, b))
    if not ta or not tb or not _same_first(ta[0], tb[0]):
        return False
    if len(ta) == 1 or len(tb) == 1:  # only a first name was given
        return True
    la, lb = ta[-1], tb[-1]
    return la == lb or (min(len(la), len(lb)) >= 4 and SequenceMatcher(None, la, lb).ratio() >= 0.8)


@dataclass
class Match:
    contact_id: str | None = None   # link to this one automatically
    ask_about: str | None = None    # might be the same person as this one
    reason: str = ""


def find_match(name, email_norm, phone, candidates: list[dict]) -> Match:
    """candidates: contacts sharing this email or phone."""
    def why(c):
        return " and ".join(
            w for w, same in (("email", email_norm and c["email_norm"] == email_norm),
                              ("phone", phone and c["phone"] == phone)) if same)

    # Email first: it is the stronger identifier, and the CRM's own key.
    ranked = sorted(candidates, key=lambda c: (c["email_norm"] != email_norm, c["created_at"]))
    fits = [c for c in ranked if names_fit(name, c["full_name"])]
    if fits:
        m = Match(contact_id=fits[0]["id"], reason=f"same {why(fits[0])}, name fits")
        if len(fits) > 1:
            m.ask_about = fits[1]["id"]
            m.reason = "one enquiry matches two existing contacts"
        return m
    if ranked:
        return Match(ask_about=ranked[0]["id"], reason=f"same {why(ranked[0])}, different name")
    return Match()
