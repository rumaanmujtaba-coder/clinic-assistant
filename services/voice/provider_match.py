"""Which clinic doctor did the caller name? (owner item K-1, ADR 0039 §7)

Urdu speech often comes back from ASR in Urdu script ("ڈاکٹر اریبہ اختر") while the provider list
holds "Dr Areeba Akhtar" (and, for seeded providers, an Urdu form "ڈاکٹر اریبہ اختر"). The match is
deterministic, uses only the clinic's provider list (a name is never taken from the caller's
words) and reuses the script-insensitive phonetic skeletons of the drug-name corrector
(ADR 0029 §2: Urdu script / Devanagari / Latin -> one consonant frame).

Scores per provider (the best one wins; a tie between providers is ambiguous -> None):
  4  the full name, exactly, in either script;
  3  the full name phonetically: a run of the caller's words whose joined skeleton is at least
     FULL_MIN similar to the name's (name skeleton at least 4 letters long);
  2  the surname alone, exactly, in either script;
  1  the surname alone phonetically: same skeleton (at least 3 letters), different spelling.
A short, common name ("Ali", "Khan") therefore never matches fuzzily, only exactly.

The result only narrows which times are offered; the booking is still read back with the
doctor's name from the database and needs the caller's "yes" (ADR 0032).
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from services.speech.drugnames.phonetic import phrase_skeleton, similarity, skeleton

FULL_MIN = 0.8
_TITLES = frozenset({"dr", "doctor", "doc", "ڈاکٹر", "ڈاکٹرز", "ڈاکٹرنی", "ڈاکٹرصاحب", "صاحب",
                     "صاحبہ", "dr.", "ڈا"})  # fmt: skip
_PUNCT = re.compile(r"[.,!?؟۔،\"'“”‘’\-…:;()]")


def words(text: str) -> list[str]:
    t = unicodedata.normalize("NFC", text or "").casefold()
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")  # Urdu diacritics
    return [w for w in _PUNCT.sub(" ", t).split() if w]


def _name_parts(name: str | None) -> list[str]:
    return [w for w in words(name or "") if w not in _TITLES]


@dataclass(frozen=True)
class Provider:
    id: uuid.UUID
    display_name: str
    display_name_ur: str | None = None


def _score(text_words: list[str], p: Provider) -> int:
    t = " " + " ".join(text_words) + " "
    forms = [f for f in (_name_parts(p.display_name), _name_parts(p.display_name_ur)) if f]
    best = 0
    for parts in forms:
        if len(parts) >= 2 and " " + " ".join(parts) + " " in t:
            return 4
        if len(parts) == 1 and parts[0] in text_words and len(parts[0]) >= 3:
            best = max(best, 2)
    latin = _name_parts(p.display_name)
    if not latin:
        return best
    # full name, phonetically (any script), over runs of the caller's words
    name_skel = phrase_skeleton(latin)
    if len(latin) >= 2 and len(name_skel) >= 4:
        n = len(latin)
        for i in range(len(text_words) - n + 1):
            run = text_words[i : i + n]
            if any(w in _TITLES for w in run):
                continue
            if similarity(phrase_skeleton(run), name_skel) >= FULL_MIN:
                return 3
    # surname alone: exact in either script, else the same skeleton (cross-script spelling)
    surnames = {f[-1] for f in forms if len(f) >= 2}
    if any(s in text_words and len(s) >= 3 for s in surnames):
        return max(best, 2)
    sur_skel = skeleton(latin[-1]) if len(latin) >= 2 else ""
    if len(sur_skel) >= 3 and any(skeleton(w) == sur_skel for w in text_words if w not in _TITLES):
        best = max(best, 1)
    return best


def match_provider(text: str, providers: Iterable[Provider]) -> uuid.UUID | None:
    """The ONE provider the caller named; None if none or ambiguous."""
    tw = words(text)
    if not tw:
        return None
    scores = {p.id: s for p in providers if (s := _score(tw, p)) > 0}
    if not scores:
        return None
    top = max(scores.values())
    hits = [pid for pid, s in scores.items() if s == top]
    return hits[0] if len(hits) == 1 else None


def best_provider(text: str, providers: Iterable[Provider]) -> tuple[uuid.UUID | None, int]:
    """(the ONE best-scoring provider, its score 1..4) or (None, 0) if none or a tie (ADR 0040:
    the NLU combines the score with the model's choice; a weak score is asked back, "Did you
    mean Dr X?", never taken as is)."""
    tw = words(text)
    if not tw:
        return None, 0
    scores = {p.id: s for p in providers if (s := _score(tw, p)) > 0}
    if not scores:
        return None, 0
    top = max(scores.values())
    hits = [pid for pid, s in scores.items() if s == top]
    return (hits[0], top) if len(hits) == 1 else (None, 0)
