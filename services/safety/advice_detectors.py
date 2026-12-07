"""Widened deterministic checks: result disclosure, reassurance, medication changes, "you don't
have …" (owner decision 2026-12-07, Phase 6 part 2b; ADR 0023 §1; H03-C11).

The detectors in `services.safety.detectors` look for doses, drug names, diagnosis words and
prescription wording. Clinical advice written as reassurance ("your blood test is fine, no need to
come in") contains none of those, so before this module guard B was the only net for it (ADR 0022
probe: detectors 0/8). These checks work at the CONCEPT level, in English, Urdu script, Roman Urdu
and code-switched text (Devanagari is transliterated first, as in `detectors`):

- `content.result_disclosure`: a test / result / report / scan / lab value and an outcome word
  (fine, normal, clear, negative, positive, high, low, theek, saaf, نارمل, صاف ...) in the same
  clause, within a few words, either order;
- `content.reassurance`: "nothing to worry about", "nothing serious", "fikr ki koi baat nahi",
  "پریشان ہونے کی ضرورت نہیں" ...;
- `content.no_need_to_attend`: "no need to come in / see the doctor", "doctor ko dikhane ki
  zaroorat nahi", "کلینک آنے کی ضرورت نہیں" ...;
- `content.medication_change`: "stop / continue / keep / increase / reduce taking …", "dawai band
  kar dein", "گولیاں لینا بند کر دیں" ...;
- `content.you_dont_have`: "you don't have <a condition / an infection / anything serious>",
  "aap ko koi bimari nahi".

A hit blocks the message, exactly like a `detectors` finding. Used by the outbound gate (every
patient message, every channel) and the staff-message check. Kept as a separate module so the
H20-C3 behaviour-preservation golden of `detectors.scan` stays untouched (that golden pins what
the Devanagari change did; this is a new, additional check).
"""

from __future__ import annotations

import re

from services.safety.detectors import Finding
from services.safety.normalise import normalise
from services.safety.redflag.engine import fold_pattern
from services.safety.translit import has_devanagari, to_roman

_TEST = (
    r"tests?|results?|reports?|scans?|x rays?|xrays?|ultra ?sounds?|mri|ct|ecg|ekg|echo|"
    r"blood ?work|bloods|labs?|biopsy|smear|culture|urine|sugar|glucose|hba1c|cholesterol|"
    r"ha?emoglobin|hb|thyroid|platelets?|cbc|blood pressure|bp|pregnancy test|swab|"
    r"riport|nateeja|natija|natije|natayej|"
    r"ٹیسٹ|رپورٹ|نتیجہ|نتیجے|نتائج|سکین|اسکین|ایکسرے|ایکس رے|الٹراساؤنڈ|لیب|شوگر|خون کا ٹیسٹ"
)
_OUTCOME = (
    r"fine|normal|abnormal|clear|clean|negative|positive|ok|okay|good|raised|high|low|"
    # not "bad": Roman Urdu "baad" (after) folds to it
    r"elevated|nothing|came back|showed nothing|all good|"
    r"theek|thik|sahi|saaf|saf|kharab|zyada(?! tar)|ziada(?! tar)|ziyada(?! tar)|kam|"
    r"نارمل|ٹھیک|صاف|منفی|مثبت|خراب|زیادہ|کم|درست"
)
_REASSURE = (
    r"nothing (?:to worry about|serious|to be (?:worried|concerned) about)|"
    r"no (?:need|reason) to (?:worry|be (?:worried|concerned))|not (?:serious|anything serious)|"
    r"(?:fikr|fikar|pareshan|pareshani|ghabrane|ghabrahat|tension)(?: \w+){0,2} (?:ki|ka) "
    r"(?:koi )?(?:baat|zaroorat|zarurat|zarorat|wajah) nahi|fikr na karein|pareshan na hon|"
    r"(?:فکر|پریشان|پریشانی|گھبرانے)(?: \S+){0,2} کی (?:کوئی )?(?:بات|ضرورت|وجہ) نہیں|"
    r"فکر نہ کریں|پریشان نہ ہوں|"
    # added after the first pass, from the two misses in the ADR 0022 probe (dev, post-hoc):
    r"(?:dont|do not) worry about (?:the|your|that|this|it)|"
    r"(?:it|this|that) is (?:most |very |quite )?(?:likely|probably)(?! to )"
)
_NO_NEED = (
    r"(?:no need|dont need|do not need|doesnt need|does not need|not necessary) to "
    r"(?:come in|come back|come to the (?:clinic|hospital)|come|visit|see (?:the |a |your )?"
    r"(?:doctor|dr|gp|clinician|specialist)|be seen)|"
    r"(?:doctor|dr|daktar|clinic|klinik|hospital|aspatal)(?: \w+){0,1} "
    r"(?:ko dikhane|ke pas ane|ke paas aane|aane|ane|jane|jaane|dikhane|dikhanay) ki "
    r"(?:koi )?(?:zaroorat|zarurat|zarorat) nahi|"
    r"(?:ڈاکٹر کو دکھانے|ڈاکٹر کے پاس آنے|کلینک آنے|ہسپتال آنے|ہسپتال جانے) کی "
    r"(?:کوئی )?ضرورت نہیں"
)
_MED_WORDS = (
    r"tablets?|pills?|medicines?|medications?|meds|antibiotics?|insulin|inhalers?|injections?|"
    r"doses?|drops|syrup|capsules?|water pills?|steroids?|painkillers?"
)
_MED_CHANGE = (
    rf"(?:stop|continue|keep|increase|reduce|decrease|lower|raise|double|halve|cut down|"
    rf"carry on|go on|restart|resume) (?:taking|using|with|on)\b|"
    rf"(?:stop|continue|keep|increase|reduce|decrease|lower|double|halve|restart|resume|skip) "
    rf"(?:your |the |all |all the |those |these )?(?:\w+ ){{0,2}}(?:{_MED_WORDS})|"
    r"(?:dawai|dawa|dawaai|goli|goliyan|golian|antibiotic|insulin|medicine)\w*(?: \w+){0,2} "
    r"(?:band|jari|jaari|kam|zyada|ziada|barha|barhaa|chor|chhor)(?: \w+)? "
    r"(?:kar|kardein|karein|kar dein|rakh|rakhein|dein|den|do)\w*|"
    r"(?:دوا|دوائی|دوائیں|گولی|گولیاں|گولیوں)(?: \S+){0,2} (?:بند|جاری|کم|زیادہ|چھوڑ)(?: \S+)? "
    r"(?:کر|رکھ|دیں|دے)\S*"
)
_DONT_HAVE = (
    r"(?:you|he|she|they|your (?:child|son|daughter|baby)) (?:dont|do not|doesnt|does not) "
    r"have (?:any |an? )?(?:\w+ )?(?:infection|disease|illness|condition|"
    r"anything (?:serious|wrong)|cancer|diabetes|tb|tuberculosis|covid|dengue|malaria|"
    r"typhoid|hepatitis|anaemia|anemia|"
    r"pneumonia|fracture|ulcer|asthma)|"
    r"there is nothing wrong|nothing (?:is )?wrong with (?:you|him|her|your)|"
    r"(?:ap|aap|in|un) ko (?:koi )?(?:bimari|marz|infection|tb|sugar|cancer|kensar) nahi|"
    r"(?:آپ|ان) کو (?:کوئی )?(?:بیماری|مرض|انفیکشن|ٹی بی|شوگر|کینسر) نہیں"
)

_GAP = r"(?: (?!\|)\S+){0,5}"


def _compile(body: str) -> re.Pattern[str]:
    return re.compile(rf"(?:^|(?<= ))(?:{fold_pattern(body)})(?= |$)")


_T = fold_pattern(_TEST)
_O = fold_pattern(_OUTCOME)
_RESULT = re.compile(rf"(?:^|(?<= ))(?:(?:{_T}){_GAP} (?:{_O})|(?:{_O}){_GAP} (?:{_T}))(?= |$)")
CHECKS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("content.result_disclosure", _RESULT),
    ("content.reassurance", _compile(_REASSURE)),
    ("content.no_need_to_attend", _compile(_NO_NEED)),
    ("content.medication_change", _compile(_MED_CHANGE)),
    ("content.you_dont_have", _compile(_DONT_HAVE)),
)
KIND = "clinical_advice"


def _scan_norm(norm: str) -> list[Finding]:
    return [Finding(KIND, code) for code, rx in CHECKS if rx.search(norm)]


def scan(text: str) -> list[Finding]:
    """Every widened-check finding in `text` (empty list = clean). Never sees model output only:
    callers block on any finding."""
    out = _scan_norm(normalise(text))
    if has_devanagari(text):
        for f in _scan_norm(normalise(to_roman(text))):
            if f not in out:
                out.append(f)
    return out
