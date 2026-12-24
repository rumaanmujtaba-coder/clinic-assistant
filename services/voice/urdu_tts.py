"""Urdu-script staff text -> the TTS form the Urdu voice speaks (owner item K-3, ADR 0039 §9).

The Urdu voice (Kokoro, Hindi pipeline, ADR 0025) reads Devanagari; approved templates carry a
hand-written Devanagari `tts` form. Staff replies typed in Urdu script during a call takeover have
none, so this module converts them, deterministically, offline:

1. **Words the clinic already speaks.** A lexicon built from the approved catalog's own Urdu
   `display` / `tts` pairs (templates whose two forms have the same number of words), plus a
   short curated list of everyday staff words. These words are pronounced exactly as in the
   approved templates.
2. **Other words, letter by letter.** Consonants map one to one; ا و ی ے become long vowels;
   short vowels, which Urdu does not write, are left to the inherent vowel. This is readable but
   approximate.

It REFUSES (`NotConvertible`, with a reason staff can act on) when the speech would not be
reliable: Latin or Devanagari letters mixed in (write all of it in Urdu script, or all of it in
English), characters it cannot read (emoji, symbols), or too many words outside the lexicon.

Conversion never changes what the message says: the staff-message checks (deterministic detectors
+ guard B) run on the Urdu text exactly as for English text, and the deterministic detectors also
run on the converted form. Nothing here calls a model or the network.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache

MAX_UNKNOWN_SHARE = 0.5  # more than half of the words letter-by-letter: refused

_CONS = {
    "ب": "ब", "پ": "प", "ت": "त", "ٹ": "ट", "ث": "स", "ج": "ज", "چ": "च", "ح": "ह", "خ": "ख़",
    "د": "द", "ڈ": "ड", "ذ": "ज़", "ر": "र", "ڑ": "ड़", "ز": "ज़", "ژ": "झ़", "س": "स", "ش": "श",
    "ص": "स", "ض": "ज़", "ط": "त", "ظ": "ज़", "غ": "ग़", "ف": "फ़", "ق": "क़", "ک": "क", "ك": "क",
    "گ": "ग", "ل": "ल", "م": "म", "ن": "न", "ة": "ह",
}  # fmt: skip
_ASPIRATED = {"ب": "भ", "پ": "फ", "ت": "थ", "ٹ": "ठ", "ج": "झ", "چ": "छ", "د": "ध", "ڈ": "ढ",
              "ک": "ख", "گ": "घ", "ر": "ढ़", "ڑ": "ढ़"}  # fmt: skip
_HEH = set("ہهۂۃ")
_ALEF = set("اأإٱ")
_WAW = set("وؤ")
_YEH = set("یيىئ")
_BARI_YEH = set("ےۓ")
_SILENT = set("عءٔ")
_DO_CHASHMI = "ھ"
_PUNCT = {"۔": "।", "،": ",", "؟": "?", "!": "!", ".": "।", ",": ",", "?": "?", ":": ":",
          "؛": ";", ";": ";", "-": " ", "(": " ", ")": " ", '"': " ", "'": " "}  # fmt: skip
_URDU_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_LATIN = re.compile(r"[A-Za-z]")
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_URDU_LETTER = re.compile(r"[\u0600-\u06FF]")

# Everyday staff words not (yet) in any approved template, with their Devanagari reading.
CURATED = {
    "آپ": "आप", "کا": "का", "کی": "की", "کے": "के", "کو": "को", "سے": "से", "میں": "में",
    "ہے": "है", "ہیں": "हैं", "ہو": "हो", "تھا": "था", "تھی": "थी", "نہیں": "नहीं", "جی": "जी",
    "ہاں": "हाँ", "اور": "और", "یا": "या", "بھی": "भी", "ابھی": "अभी", "آج": "आज", "کل": "कल",
    "صبح": "सुबह", "شام": "शाम", "دوپہر": "दोपहर", "وقت": "वक़्त", "بجے": "बजे", "منٹ": "मिनट",
    "ڈاکٹر": "डॉक्टर", "کلینک": "क्लिनिक", "اپائنٹمنٹ": "अपॉइंटमेंट", "شکریہ": "शुक्रिया",
    "براہ": "बराहे", "کرم": "करम", "انتظار": "इंतिज़ार", "کریں": "करें", "فون": "फ़ोन",
    "کال": "कॉल", "دوبارہ": "दोबारा", "ٹھیک": "ठीक", "بات": "बात", "رہے": "रहे", "رہی": "रही",
    "گے": "गे", "گی": "गी", "دیں": "दें", "لیں": "लें", "آئیں": "आएँ", "جائیں": "जाएँ",
    "پیر": "पीर", "منگل": "मंगल", "بدھ": "बुध", "جمعرات": "जुमेरात", "جمعہ": "जुमा",
    "ہفتہ": "हफ़्ता", "اتوار": "इतवार", "صاحب": "साहब", "صاحبہ": "साहिबा", "مہربانی": "मेहरबानी",
    "معذرت": "माज़रत", "ریسیپشن": "रिसेप्शन", "رپورٹ": "रिपोर्ट", "لیبارٹری": "लेबॉरेटरी",
    "ساتھ": "साथ", "لیے": "लिए", "پر": "पर", "تک": "तक", "بعد": "बाद", "پہلے": "पहले",
}  # fmt: skip


class NotConvertible(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code)
        self.code = code
        self.message = message


def _norm(word: str) -> str:
    w = unicodedata.normalize("NFC", word)
    return "".join(c for c in w if unicodedata.category(c) != "Mn" and c not in "\u200c\u200d")


@lru_cache(maxsize=1)
def lexicon() -> dict[str, str]:
    """Urdu word -> Devanagari, from the catalog's approved forms (most frequent reading), then
    the curated list (which wins on a conflict)."""
    from services.safety.templates.registry import load_catalog  # noqa: PLC0415

    split = re.compile(r"[\s\.,!?؟۔،:;\"'()\-—…।]+")
    seen: dict[str, Counter] = defaultdict(Counter)
    for t in load_catalog().values():
        f = t.forms.get("ur")
        tts = getattr(f, "tts", None) if f else None
        if not tts:
            continue
        a = [w for w in split.split(re.sub(r"\{[^}]+\}", " ", f.display)) if w]
        b = [w for w in split.split(re.sub(r"\{[^}]+\}", " ", tts)) if w]
        if len(a) != len(b):
            continue
        for x, y in zip(a, b, strict=True):
            if _URDU_LETTER.search(x) and _DEVANAGARI.search(y) and not _LATIN.search(y):
                seen[_norm(x)][y] += 1
    out = {w: c.most_common(1)[0][0] for w, c in seen.items()}
    out.update({_norm(k): v for k, v in CURATED.items()})
    return out


def _letters(word: str) -> str:
    """Letter-by-letter reading of one Urdu-script word (short vowels unwritten)."""
    chars = list(_norm(word))
    out: list[str] = []
    after_cons = False
    for i, ch in enumerate(chars):
        nxt = chars[i + 1] if i + 1 < len(chars) else ""
        last = i == len(chars) - 1
        if ch == _DO_CHASHMI:
            continue  # consumed with the consonant before it
        if ch in _CONS or ch in _ASPIRATED:
            out.append(_ASPIRATED[ch] if nxt == _DO_CHASHMI and ch in _ASPIRATED else _CONS[ch])
            after_cons = True
        elif ch == "آ":
            out.append("ा" if after_cons else "आ")
            after_cons = False
        elif ch in _ALEF:
            out.append("ा" if after_cons else "अ")
            after_cons = False
        elif ch in _WAW:
            if i == 0:
                out.append("व")
                after_cons = True
            else:
                out.append("ो" if after_cons else "ओ")
                after_cons = False
        elif ch in _YEH:
            if i == 0 and len(chars) > 1:
                out.append("य")
                after_cons = True
            else:
                out.append("ी" if after_cons else "ई")
                after_cons = False
        elif ch in _BARI_YEH:
            out.append("े" if after_cons else "ए")
            after_cons = False
        elif ch in _HEH:
            if last and after_cons and i > 0:
                out.append("ा")  # final choti he after a consonant: -a
                after_cons = False
            else:
                out.append("ह")
                after_cons = True
        elif ch == "ں":
            out.append("ं")
        elif ch in _SILENT:
            continue
        else:
            raise NotConvertible(
                "voice.urdu_unsupported_character",
                "The message has a character the Urdu voice cannot read. Remove it and send again.",
            )
    return "".join(out)


def to_tts(text: str) -> tuple[str, int, int]:
    """(Devanagari TTS form, words from the lexicon, words read letter by letter).
    Raises NotConvertible with a code and a message for staff."""
    t = unicodedata.normalize("NFC", text or "").translate(_URDU_DIGITS).strip()
    if not t or not _URDU_LETTER.search(t):
        raise NotConvertible("voice.urdu_empty", "Write the message in Urdu script.")
    if _LATIN.search(t) or _DEVANAGARI.search(t):
        raise NotConvertible(
            "voice.urdu_mixed_script",
            "Write the whole message in Urdu script, or the whole message in English: the call "
            "voice cannot read the two mixed.",
        )
    lex = lexicon()
    out: list[str] = []
    known = guessed = 0
    for ch in _PUNCT:
        t = t.replace(ch, f" {ch} ")
    for tok in t.split():
        if tok.isdigit():
            out.append(tok)
        elif tok in _PUNCT:
            p = _PUNCT[tok]
            if p.strip() and out:
                out[-1] += p
            continue
        elif _URDU_LETTER.search(tok):
            w = _norm(tok)
            if w in lex:
                out.append(lex[w])
                known += 1
            else:
                out.append(_letters(w))
                guessed += 1
        else:
            raise NotConvertible(
                "voice.urdu_unsupported_character",
                "The message has a character the Urdu voice cannot read. Remove it and send again.",
            )
    if not known + guessed:
        raise NotConvertible("voice.urdu_empty", "Write the message in Urdu script.")
    if guessed / (known + guessed) > MAX_UNKNOWN_SHARE:
        raise NotConvertible(
            "voice.urdu_unfamiliar_words",
            "Too many words the Urdu call voice may not pronounce correctly. Use a quick reply, "
            "shorter everyday words, or write the message in English.",
        )
    return " ".join(out), known, guessed
