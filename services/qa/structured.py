"""Deterministic structured lookups over ONE patient's effective records (no model).

The question is matched against closed keyword lists (English + Roman Urdu); each match adds
`Fact`s computed in code from the already patient-filtered `Record`s (latest lab value, last
three values with a direction, current medicines, last BP, last visit, pending orders, overdue
follow-ups, referrals, missed appointments). Facts go to the 30B as a "computed from the
records" block with the record ids that support them; they never reach anyone directly.
A lab named in the question with no result yields an explicit absence fact, which helps the
model answer "Not in record" instead of substituting another test.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from dataclasses import dataclass

from services.qa.records import Record

LABS: dict[str, tuple[str, ...]] = {
    "hba1c": ("hba1c", "a1c", "glycated", "glycosylated"),
    "fbg": (
        "fasting glucose",
        "fasting blood glucose",
        "fasting sugar",
        "fbs",
        "fbg",
        "fasting blood sugar",
    ),
    "hb": ("haemoglobin", "hemoglobin", "hb"),
    "wbc": ("white cell", "white blood cell", "wbc", "leucocyte", "leukocyte"),
    "plt": ("platelet", "plt"),
    "na": ("sodium",),
    "k": ("potassium",),
    "creat": ("creatinine", "creat"),
    "urea": ("urea", "bun"),
    "ldl": ("ldl",),
    "hdl": ("hdl",),
    "tg": ("triglyceride", "tg"),
    "chol": ("total cholesterol",),
    "tsh": ("tsh", "thyroid stimulating"),
    "ft4": ("free t4", "ft4", "thyroxine"),
    "alt": ("alt", "sgpt", "alanine"),
    "bili": ("bilirubin",),
}
LOWER_IS_BETTER = {"hba1c", "creat", "ldl", "fbg", "chol", "tg", "urea", "alt", "bili"}

_TREND = re.compile(
    r"\b(trend|trends|chang\w*|better|worse|improv\w*|worsen\w*|over time|over the last|"
    r"last (three|3)|series|trajectory|kam ho|barh)\b",
    re.I,
)
_MEDS = re.compile(
    r"\b(medicines?|medications?|meds|drugs?|taking|prescri\w*|dawai|dawa|"
    r"dawaiyan|tablets?)\b",
    re.I,
)
_BP = re.compile(r"\b(bp|blood pressure)\b", re.I)
_VISIT = re.compile(
    r"\b(visit|visits|encounter|seen|came|aaya|aayi|appointment reason|"
    r"reason for)\b",
    re.I,
)
_PENDING = re.compile(
    r"\b(pending|awaiting|outstanding|still waiting|not yet resulted|"
    r"results? (are )?due)\b",
    re.I,
)
_OVERDUE = re.compile(r"\b(overdue|past (their |the )?due|missed follow|late follow)\b", re.I)
_FOLLOWUP = re.compile(r"\b(follow[- ]?ups?)\b", re.I)
_REFERRAL = re.compile(r"\b(refer\w*|specialist)\b", re.I)
_NOSHOW = re.compile(r"\b(no[- ]?shows?|missed|did not attend|dna)\b", re.I)


@dataclass(frozen=True)
class Fact:
    text: str
    record_ids: tuple[str, ...]


def _has(term: str, q: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", q) is not None


def labs_in(question: str) -> list[str]:
    q = question.lower()
    found = [code for code, terms in LABS.items() if any(_has(t, q) for t in terms)]
    # "cholesterol" alone means total cholesterol unless LDL/HDL is named.
    if "cholesterol" in q and not {"ldl", "hdl", "chol"} & set(found):
        found.append("chol")
    return found


def _num(v: object) -> str:
    return f"{float(v):g}"  # type: ignore[arg-type]


def _direction(code: str, a: float, b: float) -> str:
    change = (b - a) / a if a else 0.0
    if abs(change) < 0.05:
        return "stable"
    if code not in LABS:
        return "rising" if b > a else "falling"
    better = (b < a) == (code in LOWER_IS_BETTER)
    return ("improving" if better else "worsening") + (" (rising)" if b > a else " (falling)")


def lookups(question: str, records: list[Record], as_of: dt.date | None = None) -> list[Fact]:
    as_of = as_of or dt.date.today()
    by_table: dict[str, list[Record]] = defaultdict(list)
    for r in records:
        by_table[r.table].append(r)
    facts: list[Fact] = []

    results = by_table["results"]
    by_code: dict[str, list[Record]] = defaultdict(list)
    for r in results:
        if r.data.get("value") is not None:
            by_code[str(r.data["code"])].append(r)
    for rows in by_code.values():
        rows.sort(key=lambda r: (r.data["at"], r.id))
    trend = bool(_TREND.search(question))
    for code in labs_in(question):
        rows = by_code.get(code, [])
        name = LABS[code][0]
        if not rows:
            facts.append(Fact(f"No {name} result exists in this patient's approved record.", ()))
            continue
        if trend and len(rows) >= 2:
            last = rows[-3:]
            a, b = float(last[0].data["value"]), float(last[-1].data["value"])
            series = ", ".join(f"{_num(r.data['value'])} {r.data['unit']} ({r.date})" for r in last)
            facts.append(
                Fact(
                    f"Last {len(last)} {last[-1].data['display']} results, oldest first: {series}. "
                    f"Direction (first vs last): {_direction(code, a, b)}.",
                    tuple(r.id for r in last),
                )
            )
        r = rows[-1]
        facts.append(
            Fact(
                f"Most recent {r.data['display']}: {_num(r.data['value'])} {r.data['unit']} on "
                f"{r.date} ({r.data['flag'] or 'no flag'}).",
                (r.id,),
            )
        )

    if _MEDS.search(question):
        active = sorted(
            (m for m in by_table["medications"] if m.data["status"] == "active"),
            key=lambda m: (str(m.data["name"]), m.id),
        )
        if active:
            groups: dict[str, list[str]] = {}
            for m in active:
                key = f"{m.data['name']} {m.data['strength']} {m.data['frequency']}"
                groups.setdefault(key, []).append(m.id)
            lines = "; ".join(
                k if len(v) == 1 else f"{k} (x{len(v)} active prescriptions)"
                for k, v in groups.items()
            )
            facts.append(Fact(f"Current (active) medicines: {lines}.", tuple(m.id for m in active)))
        else:
            facts.append(Fact("No active medicine in this patient's record.", ()))

    if _BP.search(question):
        bps = [v for v in by_table["vitals"] if v.data.get("systolic") and v.data.get("diastolic")]
        if bps:
            v = max(bps, key=lambda v: (v.data["at"], v.id))
            facts.append(
                Fact(
                    f"Most recent blood pressure: {v.data['systolic']}/"
                    f"{v.data['diastolic']} mmHg on {v.date}.",
                    (v.id,),
                )
            )
        else:
            facts.append(Fact("No blood pressure is recorded for this patient.", ()))

    if _VISIT.search(question) and not _NOSHOW.search(question):
        encs = sorted(by_table["encounters"], key=lambda e: (e.data["at"], e.id))
        if encs:
            e = encs[-1]
            facts.append(
                Fact(
                    f"Most recent visit: {e.date}, reason: "
                    f"{e.data['complaint'] or 'not recorded'}.",
                    (e.id,),
                )
            )

    if _PENDING.search(question):
        pend = [o for o in by_table["orders"] if o.data["status"] == "ordered"]
        facts.append(
            Fact(
                "Orders still awaiting results: "
                + ("; ".join(f"{o.data['display']} ordered {o.date}" for o in pend) or "none")
                + ".",
                tuple(o.id for o in pend),
            )
        )

    if _OVERDUE.search(question) or (_FOLLOWUP.search(question) and "due" in question.lower()):
        due = sorted(
            (
                f
                for f in by_table["follow_ups"]
                if f.data["state"] in ("approved", "scheduled") and f.data["due"] < as_of
            ),
            key=lambda f: (f.data["due"], f.id),
        )
        facts.append(
            Fact(
                f"Follow-ups past their due date (as of {as_of.isoformat()}, not completed): "
                + (
                    "; ".join(
                        f"{f.data['kind']} due {f.date}: {f.data['instructions']}" for f in due
                    )
                    or "none"
                )
                + ".",
                tuple(f.id for f in due),
            )
        )

    if _REFERRAL.search(question):
        refs = sorted(by_table["referrals"], key=lambda r: (r.data["at"], r.id))
        facts.append(
            Fact(
                "Referrals: "
                + (
                    "; ".join(
                        f"{r.data['specialty']} on {r.date}: {r.data['reason']}" for r in refs
                    )
                    or "none recorded"
                )
                + ".",
                tuple(r.id for r in refs),
            )
        )

    if _NOSHOW.search(question) and re.search(r"appointment|no[- ]?show|missed", question, re.I):
        ns = [a for a in by_table["appointments"] if a.data["status"] == "no_show"]
        facts.append(
            Fact(
                f"Missed appointments (no-show): {len(ns)}"
                + (" (" + ", ".join(a.date for a in ns) + ")" if ns else "")
                + ".",
                tuple(a.id for a in ns),
            )
        )
    return facts
