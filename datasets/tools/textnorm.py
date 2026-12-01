"""Text normalisation and similarity for the leakage check (ADR 0012).

The same scenario must never sit in two splits. Exact copies are caught by hashing normalised
text; reworded copies by character 5-gram overlap. Normalisation folds the differences that do
not change meaning for this purpose:

- Unicode NFKC, lower case
- Arabic letter variants folded to their Urdu forms (ي→ی, ك→ک, ه→ہ ...), diacritics, tatweel and
  zero-width joiners removed (urdu-script-convention.md)
- every digit (Latin or Urdu) becomes 0, so "SYN-0001234" and "SYN-0009876" have the same
  skeleton
- punctuation becomes space; whitespace collapsed
"""

from __future__ import annotations

import hashlib
import unicodedata

NGRAM = 5
# Two items from different families are near-duplicates if EITHER holds (ADR 0012).
JACCARD_THRESHOLD = 0.6
CONTAINMENT_THRESHOLD = 0.8
CONTAINMENT_MIN_SHINGLES = 30

_FOLD = str.maketrans(
    {
        "ي": "ی",
        "ى": "ی",
        "ئ": "ی",
        "ك": "ک",
        "ه": "ہ",
        "ۀ": "ہ",
        "ة": "ہ",
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ـ": None,  # tatweel
        "‌": None,  # ZWNJ
        "‍": None,  # ZWJ
        "​": None,  # zero-width space
    }
)


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_FOLD).lower()
    out: list[str] = []
    for ch in text:
        cat = unicodedata.category(ch)
        if cat == "Mn":  # combining marks (harakat, etc.)
            continue
        if cat == "Nd":
            out.append("0")
        elif ch.isalnum():
            out.append(ch)
        else:
            out.append(" ")
    return " ".join("".join(out).split())


def text_sha256(text: str) -> str:
    return hashlib.sha256(normalise(text).encode("utf-8")).hexdigest()


def shingles(text: str, n: int = NGRAM) -> frozenset[str]:
    norm = normalise(text)
    if len(norm) <= n:
        return frozenset({norm}) if norm else frozenset()
    return frozenset(norm[i : i + n] for i in range(len(norm) - n + 1))


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def containment(a: frozenset[str], b: frozenset[str]) -> float:
    """Share of the smaller set found in the larger one (catches a copy embedded in a chat)."""
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def is_near_duplicate(a: frozenset[str], b: frozenset[str]) -> tuple[bool, float, float]:
    j = jaccard(a, b)
    c = containment(a, b)
    contained = c >= CONTAINMENT_THRESHOLD and min(len(a), len(b)) >= CONTAINMENT_MIN_SHINGLES
    return (j >= JACCARD_THRESHOLD or contained), j, c
