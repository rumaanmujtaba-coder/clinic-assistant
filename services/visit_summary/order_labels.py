"""Patient-facing labels for ordered tests (owner item D-1, ADR 0039 §1).

A recorded test name can reveal a condition ("Diabetes panel", "HIV test", "Thyroid function").
Such a name in a patient's after-visit summary is a diagnosis disclosure: the deterministic
checks (`content.diagnosis`) or guard B block it, and re-drafting used to produce the same
blocked text. The summary therefore NEVER shows a recorded test name. Each order is mapped to a
neutral KIND ("a blood test", "a urine test", "an X-ray", "a scan", ...) through the curated
table below, matched on the order code or the exact (normalised) display name. Anything not in
the table falls back to the generic "a test ordered by your doctor". There is no keyword
guessing: a new test name must be added here on purpose.

The labels name the KIND of test only: no organ, no condition, no result. The checks on the
summary (deterministic + guard B) are unchanged and still run on every draft.
"""

from __future__ import annotations

import re

# kind -> (EN singular, EN plural, UR singular, UR plural)
KINDS: dict[str, tuple[str, str, str, str]] = {
    "blood": ("a blood test", "blood tests", "خون کا ٹیسٹ", "خون کے ٹیسٹ"),
    "urine": ("a urine test", "urine tests", "پیشاب کا ٹیسٹ", "پیشاب کے ٹیسٹ"),
    "stool": ("a stool test", "stool tests", "پاخانے کا ٹیسٹ", "پاخانے کے ٹیسٹ"),
    "swab": ("a swab test", "swab tests", "سواب ٹیسٹ", "سواب ٹیسٹ"),
    "xray": ("an X-ray", "X-rays", "ایکسرے", "ایکسرے"),
    "scan": ("a scan", "scans", "اسکین", "اسکین"),
    "ecg": ("an ECG (heart tracing)", "ECGs (heart tracings)", "ای سی جی", "ای سی جی"),
    "other": (
        "a test ordered by your doctor",
        "tests ordered by your doctor",
        "ڈاکٹر کا لکھا ہوا ٹیسٹ",
        "ڈاکٹر کے لکھے ہوئے ٹیسٹ",
    ),
}

# Order codes used by the clinic (the synthetic generator's panels and common local codes).
BY_CODE: dict[str, str] = {
    "cbc": "blood",
    "diabetes": "blood",
    "lipid": "blood",
    "renal": "blood",
    "lft": "blood",
    "thyroid": "blood",
    "hba1c": "blood",
    "hiv": "blood",
    "hep_b": "blood",
    "hep_c": "blood",
    "urine_re": "urine",
    "urine_culture": "urine",
    "cxr": "xray",
    "ecg": "ecg",
    "us_abdomen": "scan",
}

# Exact display names, compared lower-case with spaces collapsed.
BY_NAME: dict[str, str] = {
    # blood
    "complete blood count": "blood",
    "full blood count": "blood",
    "cbc": "blood",
    "diabetes panel": "blood",
    "hba1c": "blood",
    "fasting glucose": "blood",
    "fasting blood sugar": "blood",
    "random blood sugar": "blood",
    "lipid profile": "blood",
    "lipid panel": "blood",
    "renal function": "blood",
    "renal function tests": "blood",
    "kidney function tests": "blood",
    "liver function": "blood",
    "liver function tests": "blood",
    "thyroid function": "blood",
    "thyroid function tests": "blood",
    "thyroid panel": "blood",
    "hiv test": "blood",
    "hiv screen": "blood",
    "hepatitis b test": "blood",
    "hepatitis c test": "blood",
    "hepatitis screen": "blood",
    "vitamin d": "blood",
    "iron studies": "blood",
    "electrolytes": "blood",
    "esr": "blood",
    "crp": "blood",
    # urine
    "urine test": "urine",
    "urine routine": "urine",
    "urine r/e": "urine",
    "urinalysis": "urine",
    "urine culture": "urine",
    "pregnancy test": "urine",
    # stool
    "stool test": "stool",
    "stool routine": "stool",
    # swab
    "throat swab": "swab",
    # imaging
    "chest x-ray": "xray",
    "x-ray": "xray",
    "x-ray knee": "xray",
    "x-ray spine": "xray",
    "ultrasound abdomen": "scan",
    "ultrasound": "scan",
    "ct scan": "scan",
    "mri": "scan",
    "mri scan": "scan",
    "echocardiogram": "scan",
    # ECG
    "ecg": "ecg",
    "electrocardiogram": "ecg",
}

_WS = re.compile(r"\s+")


def kind_of(code: str | None, display: str | None) -> str:
    """The curated kind of an order; `other` when it is not in the table."""
    if code and code.strip().lower() in BY_CODE:
        return BY_CODE[code.strip().lower()]
    name = _WS.sub(" ", display or "").strip().lower()
    return BY_NAME.get(name, "other")


def label(kind: str, lang: str, plural: bool = False) -> str:
    en1, en2, ur1, ur2 = KINDS.get(kind, KINDS["other"])
    if lang == "ur":
        return ur2 if plural else ur1
    return en2 if plural else en1


def labels_for(kinds: list[str], lang: str) -> list[str]:
    """One label per distinct kind, in first-seen order; plural when a kind repeats."""
    seen: dict[str, int] = {}
    for k in kinds:
        k = k if k in KINDS else "other"
        seen[k] = seen.get(k, 0) + 1
    return [label(k, lang, n > 1) for k, n in seen.items()]


def every_label() -> list[str]:
    return [x for forms in KINDS.values() for x in forms]
