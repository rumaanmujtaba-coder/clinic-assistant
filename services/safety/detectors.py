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
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from services.safety.normalise import normalise
from services.safety.redflag.engine import fold_pattern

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


_DOSE = _compile(rf"{_NUM} {_UNIT}|{_NUM}{_UNIT}|{_FREQ}")
_DIAG = _compile(rf"{_DIAG_PHRASES}|{_CONDITIONS}")
_RX = _compile(_PRESCRIPTION)


def scan(text: str) -> list[Finding]:
    """Return every finding in `text` (empty list = clean)."""
    norm = normalise(text)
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
