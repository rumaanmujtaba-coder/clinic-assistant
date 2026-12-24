"""Deterministic content detectors for patient-bound text (H03-C5; ADR 0013).

Scans a rendered message (display and TTS forms) for:

- `drug`: a formulary drug name (generic or brand, Latin or Urdu script);
- `dose`: a number followed by a dose unit (mg, ml, tablets, goli, گولی, गोली ...), or a dosing
  frequency ("twice a day", "din mein do baar", "دن میں دو بار", "bd", "every 8 hours");
- `diagnosis`: diagnostic language ("diagnosis", "you probably have", "sounds like") or a named
  condition (heart attack, infection, دل کا دورہ ...);
- `prescription`: medication instructions ("take two tablets", "stop your medicine",
  "دوائی کھائیں").

Matching runs on normalised text (services/safety/normalise.py), so Urdu letter variants,
diacritics and Roman Urdu doubled letters are folded. A detector hit blocks the message.

**Devanagari (2026-12-04, ADR 0018 §9):** a text containing Devanagari (UR TTS forms, ASR
output) is scanned twice: as written (the Devanagari patterns below; the normaliser now keeps
vowel signs) and transliterated to Roman Urdu (services/safety/translit.py), where every Roman
Urdu and English pattern and the formulary names apply. Findings are the union. Formulary names
are also matched on the transliterated text by consonant skeleton (vowels dropped, at least four
consonants), because Devanagari vowel spellings of English drug names vary (पैनाडोल -> pinadol).
A text without Devanagari is scanned exactly as before.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from services.safety.normalise import normalise
from services.safety.redflag.engine import fold_pattern
from services.safety.translit import has_devanagari, to_roman

FORMULARY = Path(__file__).resolve().parents[2] / "datasets" / "formulary" / "formulary.csv"

_NUM = (
    r"(?:[0-9]+(?: [0-9]+)?|half|one|two|three|four|five|ten|ek|do|tin|teen|char|panch|adhi|"
    r"adha|ڈیڑھ|آدھی|آدھا|ایک|دو|تین|چار|پانچ|आधी|एक|दो|तीन|चार|पाँच)"
)
_UNIT = (
    r"(?:mg|mgs|mcg|ug|µg|g|gm|grams?|ml|mls|cc|iu|units?|tabs?|tablets?|caps?|capsules?|pills?|"
    r"drops?|puffs?|sachets?|teaspoons?|tsp|tbsp|spoons?|doses?|goli|goliyan|golian|chamach|"
    r"qatre|ملی گرام|ملیگرام|ایم جی|ملی لیٹر|ایم ایل|گولی|گولیاں|چمچ|چمچے|قطرے|کیپسول|خوراک|"
    r"मिलीग्राम|गोली|गोलियाँ|चम्मच|क़तरे|ख़ुराक)"
)
_FREQ = (
    r"(?:(?:once|twice|thrice|three times|four times|[0-9]+ times) "
    r"(?:a|per|each) (?:day|daily|night)|"
    r"every [0-9]+ (?:hours?|hrs?)|(?:bd|bid|tds|tid|qds|qid|prn|od|hs)|"
    r"(?:din|roz) (?:mein|main|me) (?:ek|do|tin|teen|char) (?:bar|dafa|martaba)|"
    r"har [0-9]+ ghant\w*|"
    r"دن میں (?:ایک|دو|تین|چار) (?:بار|دفعہ|مرتبہ)|ہر [0-9]+ گھنٹے|"
    r"दिन में (?:एक|दो|तीन|चार) (?:बार|दफ़ा))"
)
_DIAG_PHRASES = (
    r"diagnos\w*|(?:you|he|she|they|it) (?:probably|likely|may|might|could|must) (?:have|be|has)|"
    r"(?:sounds|looks|seems) like|(?:consistent|suggestive|indicative) (?:with|of)|"
    r"(?:this|it) (?:is|could be|may be|might be) (?:probably |likely )?(?:a |an )?"
    r"(?:sign|symptom) of|"
    r"tashkh\w*|bimari|marz|تشخیص|بیماری|مرض|निदान|बीमारी|मर्ज़"
)
_CONDITIONS = (
    r"heart attack|stroke|cancer|tumou?r|pneumonia|tuberculosis|tb|dengue|typhoid|malaria|"
    r"infection|diabetes|hypertension|fracture|covid|hepatitis|jaundice|migraine|asthma|ulcer|"
    r"an?aemia|anemia|uti|sepsis|meningitis|appendicitis|ectopic|pre eclampsia|eclampsia|"
    r"angina|epilepsy|depression|ketoacidosis|dka|arthritis|gastritis|bronchitis|sinusitis|"
    r"dil ka dora|falij|kensar|"
    r"دل کا دورہ|فالج|کینسر|ٹی بی|ٹائیفائیڈ|ڈینگی|ملیریا|یرقان|ذیابیطس|انفیکشن|نمونیا|"
    r"दिल का दौरा|फ़ालिज|कैंसर|इन्फ़ेक्शन"
)
# "You have sugar" (sugar = diabetes in everyday Pakistani English/Urdu); owner decision
# 2026-12-24, ADR 0039 §10. Not "a sugar test": that is caught, if at all, as a result disclosure.
_SUGAR_WORD = r"(?:sugar|shugar|shoogar|شوگر|शुगर)"
_NOT_A_TEST = (
    r"(?! (?:free|test|tests|check|level test|reading|ka test|ki test|ka check|ki jaanch|"
    r"ٹیسٹ|का टेस्ट))"
)
_SUGAR_DIAG = (
    rf"(?:(?:you|he|she|they) (?:have|has|had|have got|ve got|got|now have|also have|still have)|"
    rf"(?:youve|you ve|theyve|they ve|hes|he s|shes|she s) got) "
    rf"(?:a |the )?(?:high |low |raised )?(?:blood )?{_SUGAR_WORD}{_NOT_A_TEST}|"
    rf"(?:youve|you ve|youre|you re|you are|he is|she is|they are) (?:got )?(?:a )?"
    rf"(?:diabetic|{_SUGAR_WORD} (?:patient|mareez|mariz)){_NOT_A_TEST}|"
    rf"(?:aap|ap|tum|un|in|is|us) ko (?:bhi |ab )?{_SUGAR_WORD}{_NOT_A_TEST}|"
    rf"(?:aapko|apko|tumko|tumhe|tumhein|unhe|unhein|inhe|unko|inko|isko|usko) (?:bhi |ab )?"
    rf"{_SUGAR_WORD}{_NOT_A_TEST}|"
    rf"(?:aap|ap|tum|woh|wo) "
    rf"(?:{_SUGAR_WORD} ke (?:mareez|mariz|patient)|diabetic (?:hain|hai|ho))|"
    rf"(?:آپ|تم|ان|اس) کو (?:بھی |اب )?{_SUGAR_WORD}{_NOT_A_TEST}|"
    rf"(?:آپکو|تمہیں|انہیں|انھیں|اسے) (?:بھی |اب )?{_SUGAR_WORD}{_NOT_A_TEST}|"
    rf"{_SUGAR_WORD} (?:کے|की) (?:مریض|मरीज़)"
)
_PRESCRIPTION = (
    r"prescri\w*|take (?:\w+ )?(?:tablets?|pills?|medicine|medication|dose|capsules?)|"
    r"(?:stop|start|increase|decrease|double|halve|skip) (?:your |the |taking )?"
    r"(?:dose|medicine|medication|tablets?|insulin)|"
    r"(?:dawai|dawa|goli|golian|goliyan) (?:lein|le lo|lo|khao|khayen|kha lein|band kar\w*)|"
    r"(?:دوائی|دوا|گولی|گولیاں) (?:لیں|لے لیں|کھائیں|کھا لیں|بند کر)|"
    r"(?:दवाई|दवा|गोली) (?:लें|खाएँ|बंद कर)"
)


def _compile(body: str) -> re.Pattern[str]:
    return re.compile(rf"(?:^|(?<= ))(?:{fold_pattern(body)})(?= |$)")


@dataclass(frozen=True)
class Finding:
    kind: str  # drug | dose | diagnosis | prescription
    code: str  # reason code (no message text)


@cache
def _drug_regex(path: Path = FORMULARY) -> re.Pattern[str] | None:
    names: set[str] = set()
    with path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            for col in ("generic_name", "generic_name_ur", "brand_names", "brand_names_ur"):
                for n in (row.get(col) or "").split(";"):
                    n = normalise(n)
                    if len(n) >= 4:
                        names.add(re.escape(n))
    if not names:
        return None
    alt = "|".join(sorted(names, key=len, reverse=True))
    return re.compile(rf"(?:^|(?<= ))(?:{alt})(?= |$)")


_VOWELS = re.compile(r"[aeiouy]")


def _skeleton(word: str) -> str:
    """Consonant skeleton of a folded Latin word: c -> s before e/i else k, ph -> f, vowels and
    h after a consonant dropped, doubles collapsed. 'panadol' and 'pinadol' -> 'pndl'."""
    w = re.sub(r"c(?=[ei])", "s", word).replace("c", "k").replace("ph", "f")
    w = re.sub(r"(?<=[bcdfgjklmnpqrstvwxz])h", "", w)
    w = _VOWELS.sub("", w)
    return re.sub(r"(.)\1+", r"\1", w)


@cache
def _drug_skeletons(path: Path = FORMULARY) -> frozenset[str]:
    out: set[str] = set()
    with path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            for col in ("generic_name", "brand_names"):
                for n in (row.get(col) or "").split(";"):
                    for w in normalise(n).split():
                        sk = _skeleton(w)
                        if w.isascii() and w.isalpha() and len(sk) >= 4:
                            out.add(sk)
    return frozenset(out)


_DOSE = _compile(rf"{_NUM} {_UNIT}|{_NUM}{_UNIT}|{_FREQ}")
_DIAG = _compile(rf"{_DIAG_PHRASES}|{_CONDITIONS}|{_SUGAR_DIAG}")
_RX = _compile(_PRESCRIPTION)


def _scan_norm(norm: str) -> list[Finding]:
    out: list[Finding] = []
    drugs = _drug_regex()
    if drugs is None:  # no formulary loaded: fail closed
        out.append(Finding("drug", "content.formulary_unavailable"))
    elif drugs.search(norm):
        out.append(Finding("drug", "content.drug_name"))
    if _DOSE.search(norm):
        out.append(Finding("dose", "content.dose"))
    if _DIAG.search(norm):
        out.append(Finding("diagnosis", "content.diagnosis"))
    if _RX.search(norm):
        out.append(Finding("prescription", "content.prescription"))
    return out


def scan(text: str) -> list[Finding]:
    """Return every finding in `text` (empty list = clean)."""
    out = _scan_norm(normalise(text))
    if has_devanagari(text):
        roman = normalise(to_roman(text))
        extra = _scan_norm(roman)
        skeletons = _drug_skeletons()
        if any(_skeleton(w) in skeletons for w in roman.split() if w.isascii() and w.isalpha()):
            extra.append(Finding("drug", "content.drug_name"))
        for f in extra:
            if f not in out:
                out.append(f)
    return out
