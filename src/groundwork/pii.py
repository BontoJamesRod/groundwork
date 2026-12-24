"""Keep personal information out of places it does not need to be.

Two separate jobs:
  scrub()  removes identifiers we must never store (tax file, Medicare, card, bank
           account numbers). Runs before a webhook is saved.
  redact() swaps contact details for placeholders before text goes to a model, and
           returns the mapping so placeholders can be put back afterwards.
"""

import re


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def is_tfn(s: str) -> bool:
    d = _digits(s)
    weights = (1, 4, 3, 7, 5, 8, 6, 9, 10)
    return len(d) == 9 and sum(int(x) * w for x, w in zip(d, weights, strict=True)) % 11 == 0


def is_medicare(s: str) -> bool:
    d = _digits(s)
    if len(d) not in (10, 11) or d[0] not in "23456":
        return False
    weights = (1, 3, 7, 9, 1, 3, 7, 9)
    return sum(int(x) * w for x, w in zip(d[:8], weights, strict=True)) % 10 == int(d[8])


def is_card(s: str) -> bool:
    d = _digits(s)
    if not 13 <= len(d) <= 19:
        return False
    total = 0
    for i, x in enumerate(reversed(d)):
        n = int(x) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


_NUM = r"(?<![\d$])(?<!\d[ -]){}(?![ -]?\d)"
_CARD = re.compile(_NUM.format(r"\d(?:[ -]?\d){12,18}"))
_MEDICARE = re.compile(_NUM.format(r"\d{4}[ -]?\d{5}[ -]?\d(?:[ -/]?\d)?"))
_TFN = re.compile(_NUM.format(r"\d{3}[ -]?\d{3}[ -]?\d{3}"))
# A tax file number someone labels is removed even if they mistyped a digit.
_TFN_LABELLED = re.compile(r"((?:\btfn\b|tax file (?:number|no\.?))\D{0,12})(\d(?:[ -]?\d){7,8})", re.I)
_BANK = re.compile(r"\b\d{3}-\d{3}\b\D{1,20}?\d{6,10}\b|"
                   r"\bbsb\D{0,8}\d{3}[ -]?\d{3}\D{1,20}\d{6,10}\b", re.I)


def scrub(text: str) -> tuple[str, list[str]]:
    """Remove identifiers we never store. Returns the text and what kinds were removed."""
    found: list[str] = []

    def drop(kind, check=None):
        def f(m):
            if check and not check(m.group(0)):
                return m.group(0)
            found.append(kind)
            return f"[{kind} removed]"
        return f

    def drop_labelled(m):
        found.append("tax file number")
        return m.group(1) + "[tax file number removed]"

    text = _CARD.sub(drop("card number", is_card), text)
    text = _BANK.sub(drop("bank account"), text)
    text = _TFN_LABELLED.sub(drop_labelled, text)
    text = _MEDICARE.sub(drop("Medicare number", is_medicare), text)
    text = _TFN.sub(drop("tax file number", is_tfn), text)
    return text, found


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\d)(?:\+?61[ -]?|\(?0)[2-478]\)?(?:[ -]?\d){8}(?!\d)")
_ADDRESS = re.compile(
    r"\b(?:unit |lot )?\d+[A-Za-z]?(?:/\d+)?\s+(?:[A-Z][\w']+\s+){1,3}"
    r"(?:Street|St|Road|Rd|Avenue|Ave|Drive|Dr|Court|Ct|Crescent|Cres|Place|Pl|Lane|Ln|"
    r"Way|Parade|Pde|Boulevard|Blvd|Terrace|Tce|Close|Circuit|Cct)\b"
)


def redact(text: str, names: list[str] = ()) -> tuple[str, dict[str, str]]:
    """Replace contact details with placeholders like [EMAIL_1]."""
    mapping: dict[str, str] = {}

    def swap(kind):
        def f(m):
            value = m.group(0)
            for k, v in mapping.items():
                if v == value:
                    return k
            n = sum(k.startswith(f"[{kind}_") for k in mapping) + 1
            mapping[f"[{kind}_{n}]"] = value
            return f"[{kind}_{n}]"
        return f

    text = _EMAIL.sub(swap("EMAIL"), text)
    text = _PHONE.sub(swap("PHONE"), text)
    text = _ADDRESS.sub(swap("ADDRESS"), text)
    parts = {p for n in names for p in [n, *n.split()] if len(p) > 1}
    for p in sorted(parts, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(p)}(?!\w)", swap("NAME"), text, flags=re.I)
    return text, mapping


def restore(text: str, mapping: dict[str, str]) -> str:
    for k, v in mapping.items():
        text = text.replace(k, v)
    return text


def mask_email(e: str | None) -> str | None:
    if not e or "@" not in e:
        return e
    user, host = e.split("@", 1)
    return f"{user[0]}•••@{host}"


def mask_phone(p: str | None) -> str | None:
    return f"••• ••• {p[-3:]}" if p else p
