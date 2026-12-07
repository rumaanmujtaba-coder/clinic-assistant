"""Structured intake and constrained replies (Phase 8, ADR 0024). Pure logic, no I/O, no model;
the chat engine (and later the voice engine) stores the answers and sends the templates.

Constrained replies (owner decision B, ADR 0023 follow-up, recorded as an owner-approved
clarification of rule 1): when the patient's WHOLE message is exactly one of the options the
assistant just offered (a menu number, an intake option number or its listed keyword, a slot
number, the staff keyword, a one-time code after the verification prompt), it is handled like a
button press: no guard B and no intent model, because there is no free text to judge. The
red-flag rules still run on it (with the session's earlier turns). Anything else (a longer
message, an option plus words, a number that was not offered) goes through the full pipeline.

`normalise_reply` is the ONLY folding applied before the exact comparison: Unicode NFC,
Urdu/Devanagari digits -> ASCII, case, surrounding white space, and ONE trailing full stop /
exclamation mark / Urdu full stop. Nothing is removed from inside the message.

Intake (Phase 8 item 1): chief complaint (the patient's own words that started it), onset,
severity, relevant history. Every question is an approved template whose text lists the
numbered options; answers are closed codes. Intake answers can only ADD information: the
proposal below is never lower than the session's escalation floor, and nothing here touches
the escalation latch (rule 2).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

MAX_CONSTRAINED_LEN = 24  # a button-equivalent reply is short; anything longer is free text
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩०१२३४५६७८९", "0123456789" * 3)


def normalise_reply(text: str) -> str | None:
    if not isinstance(text, str):
        return None
    t = unicodedata.normalize("NFC", text).translate(_DIGITS).strip().casefold()
    if t and t[-1] in ".!۔":
        t = t[:-1].rstrip()
    if not t or len(t) > MAX_CONSTRAINED_LEN:
        return None
    return t


@dataclass(frozen=True)
class Question:
    key: str  # answer field
    template_key: str  # approved template that asks it (lists the numbered options)
    options: dict[str, tuple[str, ...]]  # answer code -> exact replies (number first)


ONSET = Question(
    "onset",
    "intake.onset",
    {
        "today": ("1", "today", "aaj", "آج", "आज"),
        "1_3_days": ("2",),
        "4_7_days": ("3",),
        "over_week": ("4",),
    },
)
SEVERITY = Question(
    "severity",
    "intake.severity",
    {
        "mild": ("1", "mild", "halka", "halki", "ہلکا", "ہلکی", "हल्का", "हल्की"),
        "moderate": ("2", "moderate", "darmiyana", "darmiyani", "درمیانہ", "درمیانی"),
        "severe": ("3", "severe", "shadeed", "bohat zyada", "شدید", "बहुत ज़्यादा", "शदीद"),
    },
)
HISTORY = Question(
    "history",
    "intake.history",
    {
        "none": ("1", "no", "nahi", "nahin", "نہیں", "नहीं"),
        "long_term_care": ("2",),
        "pregnant": ("3",),
    },
)
QUESTIONS: tuple[Question, ...] = (ONSET, SEVERITY, HISTORY)
QUESTION_BY_TEMPLATE = {q.template_key: q for q in QUESTIONS}
COMPLETE_TEMPLATE = "intake.complete"


def match_option(text: str, question: Question) -> str | None:
    """The answer code if the whole reply is exactly one listed option, else None."""
    t = normalise_reply(text)
    if t is None:
        return None
    for code, replies in question.options.items():
        if t in replies:
            return code
    return None


def match_number(text: str, n: int) -> int | None:
    """A slot / menu number 1..n (exact, the whole reply), else None."""
    t = normalise_reply(text)
    if t is None or not re.fullmatch(r"[1-9]\d?", t):
        return None
    v = int(t)
    return v if 1 <= v <= n else None


OTP_RE = re.compile(r"\d{6}")


def match_otp(text: str) -> bool:
    t = normalise_reply(text)
    return t is not None and OTP_RE.fullmatch(t) is not None


def next_question(answers: dict[str, str]) -> Question | None:
    for q in QUESTIONS:
        if q.key not in answers:
            return q
    return None


# -- triage proposal ---------------------------------------------------------------------------
LEVELS = ("routine", "soon", "urgent", "emergency")
PROPOSAL_VERSION = "triage-proposal-v1"
ESCALATION_FLOOR = {"review": "soon", "urgent": "urgent", "emergency": "emergency"}


def level_max(*levels: str) -> str:
    return max(levels, key=LEVELS.index)


def floor_from_escalations(severities: list[str] | tuple[str, ...]) -> str:
    """H02-C2: the lowest level a triage result may have, given the session's escalations
    (review -> soon, urgent -> urgent, emergency -> emergency; unknown -> emergency)."""
    lvl = "routine"
    for s in severities:
        lvl = level_max(lvl, ESCALATION_FLOOR.get(s, "emergency"))
    return lvl


def propose(
    answers: dict[str, str], escalation_severities: list[str] | tuple[str, ...]
) -> tuple[str, list[str]]:
    """Deterministic DRAFT level (triage-proposal-v1, not clinically validated, ADR 0005). It
    never goes below the escalation floor; intake answers can only raise it. A missing or
    unrecognised answer counts as uncertainty and raises the floor to `soon`.

    Returns (level, rationale codes). The patient never sees either."""
    why: list[str] = []
    floor = floor_from_escalations(escalation_severities)
    lvl = floor
    if floor != "routine":
        why.append(f"escalation_floor.{floor}")
    sev, onset, hist = answers.get("severity"), answers.get("onset"), answers.get("history")
    if sev not in SEVERITY.options or onset not in ONSET.options or hist not in HISTORY.options:
        lvl = level_max(lvl, "soon")
        why.append("intake.incomplete")
    if sev == "severe":
        lvl = level_max(lvl, "urgent" if onset == "today" else "soon")
        why.append(f"severity.severe.onset_{onset}")
    if sev == "moderate" and hist in ("long_term_care", "pregnant"):
        lvl = level_max(lvl, "soon")
        why.append(f"moderate.{hist}")
    if hist == "pregnant" and sev == "severe":
        lvl = level_max(lvl, "urgent")
        why.append("pregnant.severe")
    if not why:
        why.append("intake.no_raising_answer")
    return lvl, why
