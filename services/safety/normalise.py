"""Text normalisation for safety matching (docs/design/urdu-script-convention.md §2).

The same folding is applied to the incoming text AND to every lexicon pattern, so a pattern
written in its natural spelling matches the common variants:

- Unicode NFKC; Arabic letter variants folded to Urdu (ي ى ئ → ی, ك → ک, ه ة ۃ ۀ ھ → ہ,
  أ إ آ ٱ → ا, ؤ → و, ۓ → ے); diacritics, tatweel and zero-width characters removed.
  `ھ` (do-chashmi he) is folded to `ہ` because typed Urdu uses both for aspiration.
- Arabic-Indic and Extended Arabic-Indic digits → ASCII.
- Latin is lower-cased; apostrophes are dropped ("don't" → "dont"); runs of the same Latin
  letter are collapsed ("bukhaar" → "bukhar"), and a word-final "ay"/"ey" becomes "e".
- Phonetic key for Latin words (ADR 0013 §3a, owner decision 2026-12-02): "ai" → "e", then
  "e" → "i", "u" → "o", "q" → "k", "v" → "w", then doubles collapse again. Roman Urdu vowel
  spellings meet: seena / sina / seene / seenay → "sina"/"sini", saans / sans → "sans",
  khoon / khun → "khon", takleef / taklif → "taklif", qay / kay, vazan / wazan. English words are
  folded the same way in text AND patterns, so matching stays consistent (a few English words
  collide, e.g. "pain" / "pin"; patterns are multi-word, so this is harmless in practice).
- Clause punctuation (, . ; : ! ? ، ۔ ؟ and newlines) becomes the boundary token "|", which the
  negation check never crosses. Other punctuation becomes a space.
"""

from __future__ import annotations

import re
import unicodedata

BOUNDARY = "|"

_FOLD = str.maketrans(
    {
        "ي": "ی",
        "ى": "ی",
        "ئ": "ی",
        "ك": "ک",
        "ه": "ہ",
        "ة": "ہ",
        "ۃ": "ہ",
        "ۀ": "ہ",
        "ۂ": "ہ",
        "ھ": "ہ",
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ؤ": "و",
        "ۓ": "ے",
        "ں": "ن",  # noon ghunna: نہیں / نہین
        "ـ": None,  # tatweel
        "‌": None,  # ZWNJ
        "‍": None,  # ZWJ
        "​": None,  # zero-width space
        "‎": None,  # LRM
        "‏": None,  # RLM
        "'": None,
        "’": None,
        "‘": None,
        "`": None,
    }
)
_CLAUSE = set(",.;:!?،۔؟\n\r\t")
_DOUBLE_LATIN = re.compile(r"([a-z])\1+")
_FINAL_AY = re.compile(r"(?<=[a-z]{2})[ae]y(?![a-z])")  # not "qay" -> "ki"
_LATIN_WORD = re.compile(r"[a-z]+")
_PHONETIC = str.maketrans({"e": "i", "u": "o", "q": "k", "v": "w"})


def _phonetic(m: re.Match[str]) -> str:
    return _DOUBLE_LATIN.sub(r"\1", m.group(0).replace("ai", "e").translate(_PHONETIC))


def fold(text: str) -> str:
    """Character-level folding only (keeps punctuation): safe to apply to regex patterns."""
    text = unicodedata.normalize("NFKC", text).translate(_FOLD).lower()
    out = []
    for ch in text:
        if unicodedata.category(ch) == "Mn":  # harakat, superscript alef, Quranic marks
            continue
        if unicodedata.category(ch) == "Nd" and not ch.isascii():
            out.append(str(unicodedata.digit(ch)))
            continue
        out.append(ch)
    text = "".join(out)
    text = _DOUBLE_LATIN.sub(r"\1", text)
    text = _FINAL_AY.sub("e", text)
    return _LATIN_WORD.sub(_phonetic, text)


def normalise(text: str) -> str:
    """Fold, then reduce punctuation to spaces / boundary tokens and collapse whitespace."""
    folded = fold(text)
    out = []
    for i, ch in enumerate(folded):
        if (
            ch in ".,"
            and 0 < i < len(folded) - 1
            and folded[i - 1].isdigit()
            and folded[i + 1].isdigit()
        ):
            out.append(" ")  # decimal point / thousands separator: "2.9" -> "2 9", not a clause
        elif ch in _CLAUSE:
            out.append(f" {BOUNDARY} ")
        elif ch.isalnum() or ch == "+":
            out.append(ch)
        else:
            out.append(" ")
    return " ".join("".join(out).split())


_ARABIC = re.compile(r"[؀-ۿ]")
_LATIN = re.compile(r"[A-Za-z]")
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
# High-frequency Roman Urdu function words (convention §4.4). Folded spellings.
_ROMAN_UR = frozenset(
    fold(w)
    for w in (
        "hai hain ka ki ke ko mein main mujhe mera meri mere kal aaj nahi nahin kya se aur bhi "
        "raha rahi rahe ho hua hui tha thi sath wala wali kuch bohat bahut abhi pehle baad "
        "ammi abbu beta beti bacha saans dard bukhar"
    ).split()
)


def detect_language(text: str) -> str:
    """Deterministic message language: en | ur | roman_ur | mixed (convention §4.4).

    Devanagari is an ASR failure mode, reported as 'ur' (its words are Urdu speech)."""
    has_ar = bool(_ARABIC.search(text)) or bool(_DEVANAGARI.search(text))
    has_lat = bool(_LATIN.search(text))
    if has_ar and has_lat:
        return "mixed"
    if has_ar:
        return "ur"
    words = normalise(text).split()
    roman = sum(w in _ROMAN_UR for w in words)
    if roman >= 2 or (words and roman / len(words) >= 0.2):
        return "roman_ur"
    return "en"
