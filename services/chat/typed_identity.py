"""C-a (owner chat test 2026-12-23, conversation 6a2e956b; ADR 0038 §1): identity details typed
into the chat are found IN CODE, before any model call.

What happened: the patient typed their MRN and date of birth as a chat message. The whole text
went to guard B and the red-flag classifier (the shared 30B), guard B labelled it "unsafe", the
re-ask sent `chat.verify_needed` again, and the next attempt did the same. The exclusion "identity
details never go to a model" (ADR 0030 §6) covered the call's identity steps and the chat's
verification FORM, not a chat MESSAGE.

`parse()` is closed-world and deterministic: an MRN (the clinic's prefix, or after an "MRN" label),
a Pakistani mobile / E.164 number, and a full date of birth (day, month and year, not in the
future, counted only next to an identifier, after a "date of birth" word or while the
verification prompt is open). It returns the identifiers and the message with every one of them
replaced by a fixed placeholder (`redacted`). Only the redacted text is stored as transcript and
shown to a model (the classifier and guard B still check EVERY message, ADR 0031); the red-flag
rules (code, no model) run on what was typed. Nothing here is logged.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import unicodedata
from dataclasses import dataclass

MRN_PREFIX = os.environ.get("CLINIC_MRN_PREFIX", "SYN-")
MRN_DIGITS = int(os.environ.get("CLINIC_MRN_DIGITS", "6"))
PLACEHOLDER = {"mrn": "[MRN]", "phone": "[phone number]", "dob": "[date of birth]"}
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩०१२३४५६७८९", "0123456789" * 3)

_MRN_PREFIXED = re.compile(
    rf"(?<![\w-]){re.escape(MRN_PREFIX)}[A-Za-z0-9-]*\d[A-Za-z0-9-]*", re.IGNORECASE
)
_MRN_LABELLED = re.compile(
    r"(?i)\b(?:mrn|m\.r\.n\.?|medical record(?: number| no\.?)?|record (?:number|no\.?)|"
    r"patient (?:number|no\.?|id))\s*(?:is|number|no\.?|#)?\s*[:#=-]?\s*"
    r"(?P<v>[A-Za-z]{0,6}-?\d[\w-]{2,})"
)
_PHONE = re.compile(r"(?<![\d+])(?:\+?92[\s-]?|0)3\d{2}[\s-]?\d{3}[\s-]?\d{4}(?!\d)")
_E164 = re.compile(r"(?<![\d+])\+\d{10,14}(?!\d)")
_MONTHS = {
    m: i
    for i, names in enumerate(
        (("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",),
         ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
         ("oct", "october"), ("nov", "november"), ("dec", "december")),
        start=1,
    )
    for m in names
}  # fmt: skip
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE_NUM = re.compile(
    r"(?<!\d)(?:(?P<d>\d{1,2})[/.\-\s](?P<m>\d{1,2})[/.\-\s](?P<y>(?:19|20)\d{2})"
    r"|(?P<y2>(?:19|20)\d{2})-(?P<m2>\d{1,2})-(?P<d2>\d{1,2})"
    r"|(?P<d3>\d{2})(?P<m3>\d{2})(?P<y3>(?:19|20)\d{2}))(?!\d)"
)
_DATE_WORD = re.compile(
    rf"(?i)(?<!\w)(?:(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mn>{_MONTH_RE})\.?,?\s+"
    rf"(?P<y>(?:19|20)\d{{2}})|(?P<mn2>{_MONTH_RE})\.?\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?,?\s+"
    rf"(?P<y2>(?:19|20)\d{{2}}))(?!\w)"
)
_DOB_WORDS = re.compile(
    r"(?i)(?:\bd\.?o\.?b\b|date of birth|\bborn\b|\bbirth ?day\b|\bbirthdate\b|"
    r"paidaish|janam|تاریخ پیدائش|پیدائش|جنم)"
)


@dataclass(frozen=True)
class TypedIdentity:
    mrn: str | None
    phone: str | None
    dob: dt.date | None
    redacted: str

    @property
    def complete(self) -> bool:
        """An identifier AND a date of birth: enough to start the verification (one-time code)."""
        return (self.mrn is not None or self.phone is not None) and self.dob is not None


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text).translate(_DIGITS)


def _mrn(value: str) -> str:
    v = value.strip().upper()
    if v.isdigit():
        return f"{MRN_PREFIX}{v.zfill(MRN_DIGITS)}"
    return v


def _phone(value: str) -> str:
    d = re.sub(r"\D", "", value)
    if d.startswith("0"):
        return "+92" + d[1:]
    return "+" + d


def _date(y: str, m: str, d: str, today: dt.date) -> dt.date | None:
    try:
        v = dt.date(int(y), int(m), int(d))
    except ValueError:
        return None
    return v if dt.date(1900, 1, 1) <= v <= today else None


def parse(text: str, *, verify_open: bool = False,
          today: dt.date | None = None) -> TypedIdentity | None:  # fmt: skip
    """The identity details in a typed message, or None if there are none. Never raises."""
    if not isinstance(text, str) or not text.strip():
        return None
    today = today or dt.date.today()
    t = _norm(text)
    spans: list[tuple[int, int, str]] = []
    mrn = phone = None
    dob: dt.date | None = None
    for m in _MRN_PREFIXED.finditer(t):
        mrn = mrn or _mrn(m.group(0))
        spans.append((m.start(), m.end(), "mrn"))
    for m in _MRN_LABELLED.finditer(t):
        if any(a <= m.start("v") < b for a, b, _ in spans):
            continue
        mrn = mrn or _mrn(m.group("v"))
        spans.append((m.start("v"), m.end("v"), "mrn"))
    for rx in (_PHONE, _E164):
        for m in rx.finditer(t):
            if any(a <= m.start() < b for a, b, _ in spans):
                continue
            phone = phone or _phone(m.group(0))
            spans.append((m.start(), m.end(), "phone"))
    dates: list[tuple[int, int, dt.date]] = []
    for m in _DATE_NUM.finditer(t):
        g = m.groupdict()
        v = (_date(g["y"], g["m"], g["d"], today) if g["y"] else
             _date(g["y2"], g["m2"], g["d2"], today) if g["y2"] else
             _date(g["y3"], g["m3"], g["d3"], today))  # fmt: skip
        if v is not None:
            dates.append((m.start(), m.end(), v))
    for m in _DATE_WORD.finditer(t):
        g = m.groupdict()
        mn = (g["mn"] or g["mn2"] or "").lower()
        v = _date(g["y"] or g["y2"], str(_MONTHS[mn]), g["d"] or g["d2"], today)
        if v is not None:
            dates.append((m.start(), m.end(), v))
    dob_context = bool(mrn or phone or verify_open or _DOB_WORDS.search(t))
    if dob_context:
        for a, b, v in dates:
            if any(x <= a < y for x, y, _ in spans):
                continue
            dob = dob or v
            spans.append((a, b, "dob"))
    if not spans:
        return None
    out, last = [], 0
    for a, b, kind in sorted(spans):
        if a < last:
            continue
        out.append(t[last:a])
        out.append(PLACEHOLDER[kind])
        last = b
    out.append(t[last:])
    return TypedIdentity(mrn, phone, dob, "".join(out))
