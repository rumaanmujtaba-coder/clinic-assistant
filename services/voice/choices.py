"""Spoken answers to a call's choice questions (owner call test 2026-12-23, R-1 / R-2; ADR 0036).

A call asks "press or say its number, for example the first one" and "press 1 or say change". The
chat matcher (`services.intake.flow.match_choice`) deliberately refuses bare number words ("do"
is also "give" in Roman Urdu, "2 din" is a duration), and Whisper often writes short English
words in Urdu script on a call ("ون", "اوپشن ون", "چینج", "کینسل"). Both made the expected answer
to the question on the line fail. On a CALL, and only while an option question is pending, the
whole reply is matched here against a CLOSED grammar:

    [the] [option | number | آپشن | اوپشن | نمبر ...] <n> [one | wala | والا] [please | ji | جی]

where <n> is a digit (Latin, Urdu or Devanagari), a number word (one / ek / ایک / ون / एक ...)
or an ordinal (first / pehla / پہلا ...), and n must be one of the options offered. Anything
else is not a choice (the full pipeline, with the red-flag rules first, handles it). Never a
substring match: "one of my children is ill" is free text.
"""

from __future__ import annotations

import re
import unicodedata

from services.intake.flow import _ORDINALS

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩०१२३४५६७८९", "0123456789" * 3)
_PUNCT = re.compile(r"[.,!?؟۔،\"'“”‘’\-…:;]")

NUMBER_WORDS: dict[int, tuple[str, ...]] = {
    1: ("one", "won", "ek", "aik", "ایک", "ون", "وَن", "وان", "एक"),
    2: ("two", "too", "do", "دو", "ٹو", "दो"),
    3: ("three", "tree", "teen", "tin", "تین", "تھری", "تری", "तीन"),
    4: ("four", "for", "char", "chaar", "چار", "فور", "चार"),
    5: ("five", "panch", "paanch", "پانچ", "فائیو", "پانچ", "पाँच", "पांच"),
    6: ("six", "chhe", "chay", "چھ", "سکس", "छह", "छः"),
}  # fmt: skip
_LEAD = frozenset({"the", "option", "options", "number", "nambar", "numbar",
                   "آپشن", "اوپشن", "اپشن", "آپشنز", "نمبر", "ऑप्शन", "नंबर"})  # fmt: skip
_TAIL = frozenset({"one", "wala", "wali", "wale", "waala", "waali", "option", "please", "ji",
                   "jee", "والا", "والی", "والے", "جی", "پلیز", "वाला", "वाली", "जी"})  # fmt: skip
_POLITE = frozenset({"ji", "jee", "haan", "جی", "ہاں", "जी"})

_WORD_TO_N: dict[str, int] = {}
for _n, _ws in NUMBER_WORDS.items():
    for _w in _ws:
        _WORD_TO_N[_w] = _n
for _n, _ws in _ORDINALS.items():
    for _w in _ws:
        _WORD_TO_N.setdefault(_w.casefold(), _n)


def fold(text: str) -> list[str]:
    t = unicodedata.normalize("NFC", text or "").translate(_DIGITS).casefold()
    return _PUNCT.sub(" ", t).split()


def option_number(text: str, n_options: int) -> int | None:
    """Option 1..n_options if the WHOLE spoken reply names exactly one offered option."""
    words = fold(text)
    if not words or len(words) > 5 or n_options < 1:
        return None
    while words and (words[0] in _LEAD or words[0] in _POLITE):
        words = words[1:]
    core: int | None = None
    rest = words
    if rest and rest[0].isdigit() and len(rest[0]) == 1:
        core, rest = int(rest[0]), rest[1:]
    elif rest and rest[0] in _WORD_TO_N:
        core, rest = _WORD_TO_N[rest[0]], rest[1:]
    if core is None or any(w not in _TAIL for w in rest):
        return None
    return core if 1 <= core <= n_options else None


# Change / cancel the next appointment ("press 1 or say change, press 2 or say cancel").
CHANGE = frozenset({"change", "change it", "reschedule", "change karein", "change kar dein",
                    "change karo", "badal dein", "badal do", "badlein", "tabdeel", "tabdeel karein",
                    "چینج", "چینج کریں", "چینج کر دیں", "چینج کرو", "تبدیل", "تبدیل کریں",
                    "تبدیل کر دیں", "بدل دیں", "بدل دو", "بدلیں", "री शेड्यूल", "बदल दें"})  # fmt: skip
CANCEL = frozenset({"cancel", "cancel it", "cancel karein", "cancel kar dein", "cancel karo",
                    "mansookh", "mansookh karein", "khatam karein", "کینسل", "کنسل", "کیمسل",
                    "کینسل کریں", "کینسل کر دیں", "کینسل کرو", "منسوخ", "منسوخ کریں",
                    "منسوخ کر دیں", "कैंसल", "मंसूख़"})  # fmt: skip
YES = frozenset({"یس", "ییس", "یَس", "اوکے", "او کے", "یس پلیز", "ok ji", "okay ji", "yes ji",
                 "haan haan", "جی ہاں جی", "ٹھیک", "theek", "yes yes",
                 # ADR 0041: what Whisper writes for a plain "yes" / "ji haan" on a call
                 "yes yeah", "yeah yes", "yes ok", "ok yes", "haan yes", "han ji", "ji han",
                 "haan ji haan", "ji ji", "ہاں ہاں", "جی جی", "ہاں جی ہاں", "جی بالکل",
                 "جی ٹھیک ہے", "جی یس", "یس جی", "ییپ"})  # fmt: skip
NO = frozenset(
    {
        "no no",
        "nahi nahi",
        "نہیں نہیں",
        "نہیں جی",
        "nahi ji",
        "nahin ji",
        "نو",
        "نو نو",
        "جی نو",
        "نہ",
        "نہ جی",
        "no ji",
        "no thank you",
    }
)


def _phrase(text: str) -> str:
    words = [w for w in fold(text) if w not in {"please", "پلیز", "ji", "jee", "جی"}]
    return " ".join(words)


def appointment_action(text: str) -> str | None:
    """'change' | 'cancel' | None for a reply to "press 1 or say change, press 2 or cancel"."""
    words = fold(text)
    if len(words) == 1 and words[0] in ("1", "2"):
        return "change" if words[0] == "1" else "cancel"
    p = _phrase(text)
    if p in CHANGE:
        return "change"
    if p in CANCEL:
        return "cancel"
    return None


def yes_no(text: str) -> str | None:
    """Extra spoken forms of yes / no (Urdu-script English, doubled words) for read-backs."""
    p = " ".join(fold(text))
    if p in YES:
        return "yes"
    if p in NO:
        return "no"
    return None
