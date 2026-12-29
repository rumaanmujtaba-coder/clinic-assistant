"""Whisper priming for doctor names and clinic words (ADR 0040 §3). OFF by default.

With `CLINIC_VOICE_ASR_PRIMING=1`, clinic-voice sends clinic-asr one control message at the start
of a call: `{"type": "prompt", "text": "..."}`. The ASR server gives that text to Whisper as the
preceding context of FINALS only; partial transcripts, which the red-flag rules run on while the
caller speaks, are never primed.

Off until it is measured on the ASR dev set (owner decision 2026-12-24): a prompt biases the
decoder towards its own words, so it can improve "Akhtar" and still turn a red-flag word into a
clinic word, or be echoed on silence. System data only: provider names, the kinds of doctor and
a few front-desk words. Never patient data, never medicine names (metrics-spec M-07: the prompt
must not contain the drug list).
"""

from __future__ import annotations

import os
from collections.abc import Iterable

MAX_CHARS = 400
CLINIC_WORDS = ("appointment", "book", "cancel", "change", "doctor", "clinic", "اپائنٹمنٹ",
                "ڈاکٹر", "کلینک")  # fmt: skip


def enabled() -> bool:
    return os.environ.get("CLINIC_VOICE_ASR_PRIMING", "0") == "1"


def prompt_text(providers: Iterable[tuple[str, str | None, str | None]]) -> str:
    """`providers`: (display name, Urdu name, specialty) rows. Whole terms, at most MAX_CHARS."""
    rows = list(providers)
    terms = [*CLINIC_WORDS, *(n for n, _u, _s in rows), *(u for _n, u, _s in rows if u),
             *(s.replace("_", " ") for _n, _u, s in rows if s)]  # fmt: skip
    out = ""
    for t in dict.fromkeys(" ".join(t.split()) for t in terms):
        if t and len(out) + len(t) + 2 <= MAX_CHARS:
            out += (", " if out else "") + t
    return out
