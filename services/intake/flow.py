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
from typing import Any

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


# -- widened constrained replies (owner follow-up 2026-12-07, ADR 0024 §2.1) --------------------
# A FIXED, documented list. Nothing here is a pattern over free text: every accepted reply is one
# member of CHOICE_REPLIES (built once below from these closed lists), compared after
# `normalise_reply` plus one more folding (runs of inner white space -> one space). A reply maps
# to an offered option only when it is UNAMBIGUOUS:
#   - an acknowledgement ("haan", "ji", "jee haan", "ہاں", "theek hai", "ok" ...) selects an
#     option only when exactly ONE option is on offer (e.g. the urgent same-day slot);
#   - an ordinal or option number ("pehla", "doosra wala", "option 2", "2 number", "#2" ...)
#     selects option n only if 1 <= n <= the number of options offered.
# Bare number words ("one", "two", "ek", "do") are NOT accepted: in Roman Urdu "do" also means
# "give", and "2 din" / "do din" are durations. "no N" is not accepted ("no" is a negation).
# Anything else goes through the full pipeline.
ACKS: tuple[str, ...] = (
    # English
    "yes", "yeah", "yep", "ok", "okay", "sure", "fine", "yes please", "ok please",
    # Roman Urdu / code-switched
    "haan", "han", "haa", "haan ji", "han ji", "haanji", "hanji", "ji", "jee", "g", "ji haan",
    "jee haan", "ji han", "jee han", "theek hai", "thik hai", "theek he", "thik he", "ok ji",
    "ji theek hai", "jee theek hai", "haan theek hai", "bilkul", "zaroor", "ok theek hai",
    # Urdu script
    "ہاں", "ہاں جی", "جی", "جی ہاں", "جی ہا", "ٹھیک ہے", "جی ٹھیک ہے", "ہاں ٹھیک ہے", "بالکل",
    "ضرور", "اوکے",
    # Devanagari (Urdu written in Devanagari, as in the TTS forms)
    "हाँ", "हां", "हाँ जी", "जी", "जी हाँ", "जी हां", "ठीक है", "जी ठीक है", "बिलकुल", "ज़रूर",
)  # fmt: skip
_ORDINALS: dict[int, tuple[str, ...]] = {
    1: ("first", "1st", "pehla", "pehli", "pehle", "pehlay", "pahla", "pahli", "پہلا", "پہلی",
        "پہلے", "पहला", "पहली", "पहले"),
    2: ("second", "2nd", "doosra", "doosri", "doosre", "dusra", "dusri", "dusre", "doosray",
        "دوسرا", "دوسری", "دوسرے", "दूसरा", "दूसरी", "दूसरे"),
    3: ("third", "3rd", "teesra", "teesri", "teesre", "tisra", "tisri", "تیسرا", "تیسری",
        "تیسرے", "तीसरा", "तीसरी", "तीसरे"),
    4: ("fourth", "4th", "chautha", "chauthi", "chotha", "chothi", "چوتھا", "چوتھی", "चौथा",
        "चौथी"),
    5: ("fifth", "5th", "panchwan", "paanchwan", "panchvan", "پانچواں", "پانچویں", "पाँचवाँ",
        "पांचवां"),
    6: ("sixth", "6th", "chhata", "chhatta", "chata", "چھٹا", "چھٹی", "छठा", "छठी"),
}  # fmt: skip
_ORD_TAILS = ("", " one", " wala", " wali", " wale", " waala", " waali", " option", " والا",
              " والی", " والے", " वाला", " वाली", " वाले")  # fmt: skip
_NUM_FORMS = ("{n}", "option {n}", "option number {n}", "option no. {n}", "number {n}",
              "{n} number", "{n} wala", "{n} wali", "{n} option", "#{n}", "nambar {n}",
              "{n} nambar", "نمبر {n}", "{n} نمبر", "{n} والا", "{n} والی", "آپشن {n}",
              "{n} آپشن", "नंबर {n}", "{n} नंबर", "{n} वाला", "ऑप्शन {n}")  # fmt: skip
_POLITE_PREFIX = ("", "haan ", "han ", "ji ", "jee ", "ok ", "yes ", "ہاں ", "جی ", "हाँ ",
                  "जी ")  # fmt: skip
_POLITE_SUFFIX = ("", " ji", " jee", " جی", " जी")
MAX_CHOICE = 6  # no offer lists more than 6 options (free_slots limit=6, intake <= 4)


def _build_choice_replies() -> dict[str, int]:
    """reply -> option number (0 = acknowledgement). Built once; a closed set."""
    cores: dict[str, int] = {}
    for n in range(1, MAX_CHOICE + 1):
        for w in _ORDINALS[n]:
            for tail in _ORD_TAILS:
                cores[w + tail] = n
        for form in _NUM_FORMS:
            cores[form.format(n=n)] = n
    out: dict[str, int] = {a: 0 for a in ACKS}
    for core, n in cores.items():
        for pre in _POLITE_PREFIX:
            for suf in _POLITE_SUFFIX:
                if core == str(n) and not (pre or suf):
                    continue  # the bare number stays with match_number / match_option
                reply = pre + core + suf
                if len(reply) <= MAX_CONSTRAINED_LEN:  # longer is never compared (free text)
                    out[reply] = n
    return out


CHOICE_REPLIES: dict[str, int] = _build_choice_replies()


def match_choice(text: str, n_options: int) -> int | None:
    """Option number 1..n_options if the WHOLE reply is a listed acknowledgement / selection
    variant that maps unambiguously to one offered option; else None (full pipeline)."""
    t = normalise_reply(text)
    if t is None or n_options < 1:
        return None
    t = re.sub(r"\s+", " ", t)
    v = CHOICE_REPLIES.get(t)
    if v is None:
        return None
    if v == 0:
        return 1 if n_options == 1 else None  # an acknowledgement: only with ONE option
    return v if v <= n_options else None


def match_question(text: str, question: Question) -> str | None:
    """An intake answer: a listed option (number or keyword) or a widened choice variant."""
    code = match_option(text, question)
    if code is not None:
        return code
    n = match_choice(text, len(question.options))
    return list(question.options)[n - 1] if n else None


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


def escalation_floor(conn: Any, intake_ref: str | None, patient_id: Any) -> str:
    """H02-C2: the CURRENT floor, by the same rule Postgres applies at approval
    (`clinic.triage_floor`: open escalations of this conversation OR of this patient on any
    channel; a clinician's resolution lifts only that escalation). The one database read in
    this module: a proposal written earlier is a snapshot, the floor is live (owner bug E-x)."""
    row = conn.execute("SELECT clinic.triage_floor(%s, %s)", (intake_ref, patient_id)).fetchone()
    lvl = row[0] if row else None
    return lvl if lvl in LEVELS else "emergency"  # unreadable -> uncertainty escalates (rule 2)


def raise_to_floor(level: str, why: list[str], floor: str) -> tuple[str, list[str]]:
    """A proposal never below the floor: raised automatically, with the reason recorded as a
    rationale code (`raised_to_floor.<floor>`). Never lowers anything."""
    if level not in LEVELS:
        level = "emergency"
    if LEVELS.index(floor) > LEVELS.index(level):
        return floor, [*why, f"raised_to_floor.{floor}"]
    return level, list(why)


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
