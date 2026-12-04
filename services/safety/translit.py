"""Deterministic Devanagari -> Roman Urdu transliteration for the safety checks (H01-C6, H03-C5).

Why: Kokoro's Urdu voice reads Devanagari (UR TTS forms), and ASR can emit Urdu speech in
Devanagari. The deterministic checks (dose / drug / diagnosis / prescription detectors and the
red-flag lexicon) are written in English, Roman Urdu and Urdu script. Transliterating Devanagari
to Roman Urdu lets the existing Roman patterns read it, without a parallel Devanagari lexicon.

Scope and properties:
- Only Devanagari characters (U+0900-U+097F, U+A8E0-U+A8FF) are changed; every other character
  is passed through unchanged, so a text without Devanagari is returned **identical**
  (`has_devanagari(text) is False` -> `to_roman(text) == text`). Behaviour on non-Devanagari
  input therefore cannot change (regression test: tests/safety_core/test_devanagari.py).
- Pure function of the input: no model, no network, no state.
- Inherent vowel "a" after a consonant unless a vowel sign or virama follows; word-final schwa
  is dropped; medial schwa is dropped in V C a C V (the standard Hindi/Urdu schwa-deletion
  rule, applied right to left), so "धड़कन" -> "dharkan", "समझ" -> "samajh".
- Nukta consonants map to their Urdu sounds (क़ q, ख़ kh, ग़ gh, ज़ z, फ़ f, ड़ r, ढ़ rh).
- Anusvara and chandrabindu -> "n" inside a word ("सांस" -> "saans"); word-final
  nasalisation after a vowel is dropped, as common Roman Urdu spelling does ("नहीं" -> "nahi",
  "में" -> "me", "हैं" -> "hai").
- Danda / double danda -> "." (clause boundary for the negation check and sentence splitting).

The output is then folded by services.safety.normalise like any Roman Urdu text (doubles
collapse, e->i, u->o, ...), so "बार" -> "baar" -> "bar" meets the Roman pattern "baar".
"""

from __future__ import annotations

import re
import unicodedata

_DEVANAGARI_RE = re.compile(r"[ऀ-ॿ꣠-ꣿ]")

_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n", "ऩ": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ऱ": "r", "ल": "l", "ळ": "l", "ऴ": "l", "व": "w",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    # precomposed nukta letters (NFKC decomposes them, kept for completeness)
    "क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z", "ड़": "r", "ढ़": "rh", "फ़": "f", "य़": "y",
}  # fmt: skip
_NUKTA_FORMS = {"k": "q", "kh": "kh", "g": "gh", "j": "z", "d": "r", "dh": "rh", "ph": "f",
                "y": "y"}  # fmt: skip
_INDEPENDENT = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ॠ": "ri",
    "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e", "ऎ": "e", "ऒ": "o",
}  # fmt: skip
_MATRAS = {
    "ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri", "ॄ": "ri",
    "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o", "ॅ": "e", "ॆ": "e", "ॊ": "o",
}  # fmt: skip
_NASAL = {"ं": "n", "ँ": "n"}
_VISARGA = "ः"
_VIRAMA = "्"
_NUKTA = "़"
_DANDA = {"।": ".", "॥": "."}
_DIGITS = {chr(0x0966 + i): str(i) for i in range(10)}
_SKIP = {"ॐ": "om", "ऽ": ""}


def has_devanagari(text: str) -> bool:
    return bool(_DEVANAGARI_RE.search(text))


# A syllable unit: (kind, roman) with kind in C (consonant + inherent a), CV (consonant + matra or
# virama-less vowel), V (independent vowel), X (other: nasal, visarga, already-final consonant).
def _word(units: list[list[str]]) -> str:
    """Apply schwa deletion to one word's units and join. Unit = [kind, onset, vowel]."""
    # word-final nasalisation after a vowel is not written in common Roman Urdu spelling
    # ("नहीं" -> "nahi", "में" -> "me", "हैं" -> "hai"); medial nasals stay ("सांस" -> "saans")
    if len(units) >= 2 and units[-1][0] == "X" and units[-1][1] == "n" and units[-1][2] == "":
        if units[-2][0] in ("CV", "V"):
            units.pop()
    # gemination: a virama-killed consonant before the same consonant is written once in Roman
    # Urdu ("बच्चा" -> "bacha", "पक्का" -> "paka"); single letters also collapse in normalise()
    for i in range(len(units) - 1):
        if units[i][0] == "X" and units[i][1] and units[i][1] == units[i + 1][1]:
            units[i][1] = ""
    n = len(units)
    # word-final schwa
    if n and units[-1][0] == "C" and units[-1][2] == "a" and n > 1:
        units[-1][2] = ""
    # medial: V C(a) C V -> drop the a, right to left
    for i in range(n - 2, 0, -1):
        u = units[i]
        if u[0] != "C" or u[2] != "a":
            continue
        prev, nxt = units[i - 1], units[i + 1]
        prev_vowel = prev[2] != "" or prev[0] == "V"
        next_cv = nxt[0] in ("C", "CV") and nxt[2] != ""
        if prev_vowel and next_cv:
            u[2] = ""
    return "".join(u[1] + u[2] for u in units)


def to_roman(text: str) -> str:
    """Transliterate the Devanagari in `text` to Roman Urdu; everything else is unchanged."""
    if not has_devanagari(text):
        return text
    text = unicodedata.normalize("NFC", text)
    out: list[str] = []
    units: list[list[str]] = []

    def flush() -> None:
        if units:
            out.append(_word(units))
            units.clear()

    for ch in text:
        if ch in _CONSONANTS:
            units.append(["C", _CONSONANTS[ch], "a"])
        elif ch == _NUKTA:
            if units and units[-1][0] == "C":
                units[-1][1] = _NUKTA_FORMS.get(units[-1][1], units[-1][1])
        elif ch in _MATRAS:
            if units and units[-1][0] == "C" and units[-1][2] == "a":
                units[-1][0], units[-1][2] = "CV", _MATRAS[ch]
            else:  # stray matra: keep its sound
                units.append(["V", "", _MATRAS[ch]])
        elif ch == _VIRAMA:
            if units and units[-1][0] == "C":
                units[-1][0], units[-1][2] = "X", ""
        elif ch in _INDEPENDENT:
            units.append(["V", "", _INDEPENDENT[ch]])
        elif ch in _NASAL:
            units.append(["X", _NASAL[ch], ""])
            if len(units) >= 2 and units[-2][0] in ("CV", "V", "C"):
                units[-1][2] = ""  # nasalised vowel: no syllable of its own
        elif ch == _VISARGA:
            units.append(["X", "h", ""])
        elif ch in _DIGITS:
            flush()
            out.append(_DIGITS[ch])
        elif ch in _DANDA:
            flush()
            out.append(_DANDA[ch])
        elif ch in _SKIP:
            flush()
            out.append(_SKIP[ch])
        elif _DEVANAGARI_RE.match(ch):  # any other Devanagari sign: drop, never guess
            continue
        else:
            flush()
            out.append(ch)
    flush()
    return "".join(out)
