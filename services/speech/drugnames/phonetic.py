"""Script-insensitive phonetic keys for drug-name matching (Phase 14, draft ADR §2).

Every word, whatever script it arrived in, is reduced to the same consonant skeleton:

1. **To Roman.** Urdu script by a letter table below (short vowels are unwritten in Urdu, so
   only the consonant frame is reliable); Devanagari by `services.safety.translit.to_roman`
   (shared with the safety checks, not modified); Latin as is.
2. **Skeleton.** English spelling quirks are folded (ph→f, soft c→s, hard c/ck/q→k, x→ks, v→w,
   aspirate digraphs kh/gh/th/dh/bh/ph to their plain consonant), vowels and h are dropped,
   doubled letters collapse. `Ciproxin`, `Cyproxin` and `سپروکسن` all give `sprksn`.
3. **Similarity.** A weighted Levenshtein distance on skeletons: a substitution inside one
   sound class (p/b/f, t/d, k/g, s/z/sh/ch/j, r/l, m/n) costs 0.5, other edits cost 1.
   similarity = 1 − distance / max(len). Deterministic, no model, no network.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from services.safety.translit import has_devanagari, to_roman

# Urdu-script letter -> Roman. Vowel letters (ا و ی ے) are handled in `urdu_to_roman`.
_UR_CONS = {
    "ب": "b", "پ": "p", "ت": "t", "ٹ": "t", "ث": "s", "ج": "j", "چ": "ch", "ح": "h", "خ": "kh",
    "د": "d", "ڈ": "d", "ذ": "z", "ر": "r", "ڑ": "r", "ز": "z", "ژ": "zh", "س": "s", "ش": "sh",
    "ص": "s", "ض": "z", "ط": "t", "ظ": "z", "غ": "gh", "ف": "f", "ق": "q", "ک": "k", "ك": "k",
    "گ": "g", "ل": "l", "م": "m", "ن": "n", "ں": "n", "ہ": "h", "ھ": "h", "ه": "h", "ة": "h",
    "ۃ": "h", "ۂ": "h", "ۀ": "h",
}  # fmt: skip
_UR_SILENT = set("عءٔ")
_UR_ALEF = set("اآأإٱ")
_UR_WAW = set("وؤ")
_UR_YEH = set("یيىئےۓ")
_ARABIC_RE = re.compile(r"[؀-ۿݐ-ݿࡰ-ࣿﭐ-﷿ﹰ-﻿]")


def has_arabic(text: str) -> bool:
    return bool(_ARABIC_RE.search(text))


def urdu_to_roman(word: str) -> str:
    """Rough Roman reading of one Urdu-script word: consonants exact, vowel letters approximate.

    و and ی are consonants (w / y) at the start of a word, vowels (o / i) elsewhere."""
    out: list[str] = []
    chars = [c for c in unicodedata.normalize("NFKC", word) if unicodedata.category(c) != "Mn"]
    for i, ch in enumerate(chars):
        if ch in _UR_CONS:
            out.append(_UR_CONS[ch])
        elif ch in _UR_ALEF:
            out.append("a")
        elif ch in _UR_WAW:
            out.append("w" if i == 0 else "o")
        elif ch in _UR_YEH:
            out.append("y" if i == 0 and len(chars) > 1 else ("e" if ch in "ےۓ" else "i"))
        elif ch in _UR_SILENT:
            continue
        elif ch.isdigit():
            out.append(str(unicodedata.digit(ch)))
        elif ch.isascii():
            out.append(ch.lower())
    return "".join(out)


def to_roman_any(word: str) -> str:
    """Roman form of a word in Urdu script, Devanagari or Latin (lower-cased)."""
    if has_devanagari(word):
        word = to_roman(word)
    if has_arabic(word):
        return urdu_to_roman(word)
    return unicodedata.normalize("NFKC", word).lower()


_DIGRAPHS = (
    ("ph", "f"), ("sh", "S"), ("ch", "C"), ("zh", "z"), ("kh", "k"), ("gh", "g"), ("th", "t"),
    ("dh", "d"), ("bh", "b"), ("jh", "j"), ("ck", "k"), ("qu", "kw"),
)  # fmt: skip
_SOFT_C = re.compile(r"c(?=[eiy])")
_VOWELS = re.compile(r"[aeiouy]")
_DOUBLE = re.compile(r"(.)\1+")


@lru_cache(maxsize=65536)
def skeleton(word: str) -> str:
    """Consonant skeleton of one word or a space-joined phrase (spaces are ignored)."""
    s = "".join(ch for ch in to_roman_any(word) if ch.isalpha())
    s = s.lower()
    for a, b in _DIGRAPHS:
        s = s.replace(a, b)
    s = _SOFT_C.sub("s", s)
    s = s.replace("c", "k").replace("q", "k").replace("x", "ks").replace("v", "w")
    s = s.replace("h", "")
    s = _VOWELS.sub("", s)
    return _DOUBLE.sub(r"\1", s)


def phrase_skeleton(words: list[str] | tuple[str, ...]) -> str:
    return _DOUBLE.sub(r"\1", "".join(skeleton(w) for w in words))


_CLASSES = ("pbf", "td", "kg", "szSCj", "rl", "mn", "w")
CLASS_OF = {ch: i for i, cls in enumerate(_CLASSES) for ch in cls}


def _sub_cost(a: str, b: str) -> float:
    if a == b:
        return 0.0
    ca, cb = CLASS_OF.get(a), CLASS_OF.get(b)
    return 0.5 if ca is not None and ca == cb else 1.0


@lru_cache(maxsize=262144)
def similarity(a: str, b: str) -> float:
    """1 − weighted edit distance / max length, on two skeletons. 1.0 = identical."""
    if not a or not b:
        return 0.0
    prev = [float(j) for j in range(len(b) + 1)]
    for i, ca in enumerate(a, 1):
        cur = [float(i)] + [0.0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + _sub_cost(ca, cb))
        prev = cur
    return max(0.0, 1.0 - prev[-1] / max(len(a), len(b)))


@lru_cache(maxsize=262144)
def edit_distance(a: str, b: str) -> int:
    """Plain (unit-cost) Levenshtein distance between two skeletons."""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return prev[-1]


def strict_edits_allowed(skel: str) -> int:
    """Edits a *replacement* may differ by: none below 6 letters, one from 6 (draft ADR §3)."""
    return 0 if len(skel) < 6 else 1
