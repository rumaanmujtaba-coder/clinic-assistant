"""Parse what a phone caller SAID (ASR text) for identity verification (ADR 0026).

Used by the voice identity flow: the caller speaks an MRN, a phone number, a date of birth or a
one-time code, the ASR returns text, and this module turns that text into a value.

This is a CLOSED-WORLD parser. Every token must be a known number word, digit group, month name,
ordinal suffix or one of a small, explicit list of fillers. Anything not understood returns
None, and the caller is asked again. Nothing is ever guessed: no fuzzy matching, no partial
reads, no "best effort". Ambiguous readings (two different values possible) also return None.

Supported input: English, Urdu script, Roman Urdu (Latin-script Urdu), Devanagari number words
(digits only), ASCII digits, Urdu/Arabic-Indic/Devanagari digits, and punctuation (commas,
periods, hyphens, slashes, "،", "۔", ...), which is treated as a word break.

The Urdu-script and Roman Urdu number tables (1-99), month names and digit words below NEED A
URDU NATIVE-SPEAKER CHECK before production use (spellings and common ASR variants).

Pure module: no I/O, no dependencies, no model calls.
"""

from __future__ import annotations

import datetime
import unicodedata

__all__ = ["spoken_code", "spoken_date", "spoken_digits"]

_MIN_DIGITS = 4
_CODE_LENGTH = 6
_MIN_YEAR = 1900


def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s).casefold()


def _table(pairs: dict[str, int]) -> dict[str, int]:
    return {_nfc(k): v for k, v in pairs.items()}


def _numbered(words: tuple[str, ...]) -> dict[str, int]:
    """Index 0 is the number 1. Variants of one number are separated by "/"."""
    out: dict[str, int] = {}
    for value, entry in enumerate(words, start=1):
        for word in entry.split("/"):
            out[_nfc(word)] = value
    return out


# --------------------------------------------------------------------------------------------
# Single digits (for spoken_digits). Urdu and Roman Urdu entries: native-speaker check needed.
# --------------------------------------------------------------------------------------------
_DIGIT_WORDS: dict[str, int] = _table(
    {
        # English ("oh"/"o" are handled separately: zero only next to another digit)
        "zero": 0, "nought": 0, "one": 1, "two": 2, "three": 3, "four": 4,
        "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
        # Roman Urdu ("no" is deliberately NOT nine: it is a refusal)
        "sifar": 0, "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4,
        "panch": 5, "paanch": 5, "chhe": 6, "che": 6, "chay": 6, "chheh": 6,
        "saat": 7, "sat": 7, "aath": 8, "ath": 8, "nau": 9,
        # Urdu script
        "صفر": 0, "ایک": 1, "دو": 2, "تین": 3, "چار": 4, "پانچ": 5, "چھ": 6, "چھے": 6,
        "سات": 7, "آٹھ": 8, "نو": 9,
        # Devanagari
        "शून्य": 0, "सिफ़र": 0, "ज़ीरो": 0, "एक": 1, "दो": 2, "तीन": 3, "चार": 4,
        "पाँच": 5, "पांच": 5, "छह": 6, "छे": 6, "छः": 6, "सात": 7, "आठ": 8, "नौ": 9,
    }
)  # fmt: skip
_ZERO_OH = frozenset({"oh", "o"})
_REPEAT = {"double": 2, "triple": 3}
_DIGIT_FILLERS = frozenset(
    _nfc(w)
    for w in (
        "my", "mrn", "number", "is", "its", "the", "code", "phone",
        "mera", "meri", "hai", "میرا", "میری", "نمبر", "ہے", "کوڈ",
    )
)  # fmt: skip
# Optional MRN prefix ("SYN 000101"): accepted once, before the first digit, and dropped.
_MRN_PREFIXES: tuple[tuple[str, ...], ...] = (
    ("syn",),
    ("s", "y", "n"),
    (_nfc("ایس"), _nfc("وائی"), _nfc("این")),
)

# --------------------------------------------------------------------------------------------
# Numbers 1-99 for dates. URDU NATIVE-SPEAKER CHECK NEEDED for both tables below.
# --------------------------------------------------------------------------------------------
_URDU_1_99: dict[str, int] = _numbered(
    (
        "ایک", "دو", "تین", "چار", "پانچ", "چھ/چھے", "سات", "آٹھ", "نو", "دس",
        "گیارہ", "بارہ", "تیرہ", "چودہ", "پندرہ", "سولہ", "سترہ", "اٹھارہ", "انیس", "بیس",
        "اکیس", "بائیس", "تئیس", "چوبیس", "پچیس", "چھبیس", "ستائیس", "اٹھائیس", "انتیس", "تیس",
        "اکتیس", "بتیس", "تینتیس", "چونتیس", "پینتیس", "چھتیس", "سینتیس", "اڑتیس", "انتالیس",
        "چالیس",
        "اکتالیس", "بیالیس", "تینتالیس", "چوالیس", "پینتالیس", "چھیالیس", "سینتالیس", "اڑتالیس",
        "انچاس", "پچاس",
        "اکیاون", "باون", "ترپن", "چون", "پچپن", "چھپن", "ستاون", "اٹھاون", "انسٹھ", "ساٹھ",
        "اکسٹھ", "باسٹھ", "تریسٹھ", "چونسٹھ", "پینسٹھ", "چھیاسٹھ", "سڑسٹھ", "اڑسٹھ", "انہتر",
        "ستر",
        "اکہتر", "بہتر", "تہتر", "چوہتر", "پچہتر", "چھہتر", "ستتر", "اٹھہتر", "اناسی", "اسی",
        "اکیاسی", "بیاسی", "تراسی", "چوراسی", "پچاسی", "چھیاسی", "ستاسی", "اٹھاسی", "نواسی",
        "نوے",
        "اکانوے", "بانوے", "ترانوے", "چورانوے", "پچانوے", "چھیانوے", "ستانوے", "اٹھانوے",
        "ننانوے",
    )
)  # fmt: skip
_ROMAN_URDU_1_99: dict[str, int] = _numbered(
    (
        "ek", "do", "teen", "char/chaar", "panch/paanch", "chhe/che/chay/chheh", "saat/sat",
        "aath/ath", "nau", "das",
        "gyarah/gyara", "barah/bara", "terah/tera", "chaudah/chauda/chodah", "pandrah/pandra",
        "solah/sola", "satrah/satra", "atharah/athara", "unnees/unees", "bees",
        "ikkees/ikees", "baees/bais", "teis/teyis", "chaubees/chobees", "pachees/pachchees",
        "chhabbees/chabees", "sattaees/satais", "atthaees/athais", "untees", "tees",
        "iktees", "battees/batees", "taintees", "chauntees", "paintees", "chhattees",
        "saintees", "artees", "untalees", "chalees/chaalees",
        "iktalees", "bayalees", "taintalees", "chawalees", "paintalees", "chhiyalees",
        "saintalees", "artalees", "unchas", "pachas/pachaas",
        "ikyawan", "bawan", "tirpan", "chauwan", "pachpan", "chhappan", "sattawan", "athawan",
        "unsath", "saath",
        "iksath", "basath", "tirsath", "chaunsath", "painsath", "chhiyasath", "sarsath",
        "arsath", "unhattar", "sattar",
        "ikhattar", "bahattar", "tihattar", "chauhattar", "pachhattar", "chhihattar",
        "sathattar", "athhattar", "unasi", "assi",
        "ikyasi", "bayasi", "tirasi", "chaurasi", "pachasi", "chhiyasi", "sattasi", "athasi",
        "nawasi", "nabbe",
        "ikyanave", "banave", "tiranave", "chauranave", "pachanave", "chhiyanave", "sattanave",
        "athanave", "ninnanve",
    )
)  # fmt: skip

_EN_UNITS: dict[str, int] = _table(
    {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
     "nine": 9}
)  # fmt: skip
_EN_TEENS: dict[str, int] = _table(
    {"ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
     "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
)  # fmt: skip
_EN_TENS: dict[str, int] = _table(
    {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
     "eighty": 80, "ninety": 90}
)  # fmt: skip
_EN_ORD_UNITS: dict[str, int] = _table(
    {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7,
     "eighth": 8, "ninth": 9}
)  # fmt: skip
_EN_ORD_OTHER: dict[str, int] = _table(
    {"tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14,
     "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19,
     "twentieth": 20, "thirtieth": 30}
)  # fmt: skip
_ORD_SUFFIXES = frozenset({"st", "nd", "rd", "th"})

# One-token numbers 1-99 in any supported language (English needs two tokens above 20).
_SMALL_ONE_TOKEN: dict[str, int] = {
    **_EN_UNITS,
    **_EN_TEENS,
    **_EN_TENS,
    **_ROMAN_URDU_1_99,
    **_URDU_1_99,
}
_HUNDRED = frozenset({"hundred", "sau", _nfc("سو")})
_THOUSAND = frozenset({"thousand", "hazaar", "hazar", _nfc("ہزار")})

# Month names. Roman Urdu spellings and Urdu script: native-speaker check needed.
_MONTHS: dict[str, int] = _table(
    {
        "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4,
        "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8,
        "september": 9, "sep": 9, "sept": 9, "october": 10, "oct": 10, "november": 11,
        "nov": 11, "december": 12, "dec": 12,
        # Roman Urdu spellings
        "janwari": 1, "janwary": 1, "farwari": 2, "farvari": 2, "aprail": 4, "julai": 7,
        "agast": 8, "sitambar": 9, "aktubar": 10, "aktoobar": 10, "nawambar": 11,
        "disambar": 12,
        # Urdu script
        "جنوری": 1, "فروری": 2, "مارچ": 3, "اپریل": 4, "مئی": 5, "جون": 6, "جولائی": 7,
        "اگست": 8, "ستمبر": 9, "اکتوبر": 10, "نومبر": 11, "دسمبر": 12,
    }
)  # fmt: skip

# Date fillers: dropped wherever they occur. Kept small and explicit on purpose.
_DATE_FILLERS = frozenset(
    _nfc(w)
    for w in (
        "my", "date", "of", "birth", "is", "its", "born", "on", "the", "and",
        "meri", "mera", "paidaish", "tareekh", "tarikh", "ki", "ko", "hai",
        "میری", "میرا", "تاریخ", "پیدائش", "کو", "کی", "ہے",
    )
)  # fmt: skip

# --------------------------------------------------------------------------------------------
# Normalisation
# --------------------------------------------------------------------------------------------
_DIGIT_MAP = {
    **{0x0660 + i: str(i) for i in range(10)},  # Arabic-Indic
    **{0x06F0 + i: str(i) for i in range(10)},  # Extended Arabic-Indic (Urdu)
    **{0x0966 + i: str(i) for i in range(10)},  # Devanagari
    0x064A: "ی",  # Arabic yeh -> Farsi/Urdu yeh
    0x0649: "ی",  # alef maksura -> Urdu yeh
    0x0643: "ک",  # Arabic kaf -> keheh
    ord("'"): None,  # "it's" -> "its"
    ord("’"): None,
}


def _tokens(text: str) -> list[str]:
    """NFC, casefold, map digits, punctuation/symbols -> spaces, split digits from letters."""
    s = unicodedata.normalize("NFC", text).casefold().translate(_DIGIT_MAP)
    chars: list[str] = []
    prev_digit: bool | None = None
    for ch in s:
        cat = unicodedata.category(ch)
        if cat[0] in "PSZ" or ch.isspace():
            chars.append(" ")
            prev_digit = None
            continue
        if cat == "Cf":  # zero-width joiners etc.
            continue
        is_digit = "0" <= ch <= "9"
        if prev_digit is not None and is_digit != prev_digit:
            chars.append(" ")
        chars.append(ch)
        prev_digit = is_digit
    return "".join(chars).split()


def _is_digits(tok: str) -> bool:
    return tok.isascii() and tok.isdigit()


# --------------------------------------------------------------------------------------------
# Digits and codes
# --------------------------------------------------------------------------------------------
def _digit_kind(tok: str) -> str:
    if _is_digits(tok) or tok in _DIGIT_WORDS:
        return "num"
    if tok in _ZERO_OH:
        return "oh"
    if tok in _REPEAT:
        return "repeat"
    return "other"


def _single_digit(tok: str) -> str | None:
    if _is_digits(tok) and len(tok) == 1:
        return tok
    if tok in _DIGIT_WORDS:
        return str(_DIGIT_WORDS[tok])
    if tok in _ZERO_OH:
        return "0"
    return None


def _parse_digits(text: str, *, allow_prefix: bool) -> str | None:
    toks = _tokens(text)
    kinds = [_digit_kind(t) for t in toks]
    numeric = {"num", "oh", "repeat"}
    out: list[str] = []
    prefix_used = False
    i = 0
    while i < len(toks):
        tok, kind = toks[i], kinds[i]
        if allow_prefix and not prefix_used and not out:
            matched = next((p for p in _MRN_PREFIXES if tuple(toks[i : i + len(p)]) == p), None)
            if matched is not None:
                prefix_used = True
                i += len(matched)
                continue
        if kind == "num":
            out.append(tok if _is_digits(tok) else str(_DIGIT_WORDS[tok]))
        elif kind == "repeat":
            nxt = _single_digit(toks[i + 1]) if i + 1 < len(toks) else None
            if nxt is None:
                return None
            out.append(nxt * _REPEAT[tok])
            i += 1
        elif kind == "oh":
            # "oh"/"o" is zero only right next to another digit ("oh, my number is ..." is not).
            near = (i > 0 and kinds[i - 1] in numeric) or (
                i + 1 < len(toks) and kinds[i + 1] in numeric
            )
            if not near:
                return None
            out.append("0")
        elif tok not in _DIGIT_FILLERS:
            return None
        i += 1
    digits = "".join(out)
    return digits if len(digits) >= _MIN_DIGITS else None


def spoken_digits(text: str) -> str | None:
    """The ASCII digit string if the WHOLE utterance is a digit sequence, else None.

    Accepts digits in any supported script, digit words (English, Roman Urdu, Urdu, Devanagari),
    "double X"/"triple X", an optional leading MRN prefix ("syn", "s y n", "ایس وائی این",
    dropped) and a closed list of fillers ("my number is ..."). A leading "+" is dropped.
    Fewer than 4 digits, or any other word -> None.
    """
    return _parse_digits(text, allow_prefix=True)


def spoken_code(text: str) -> str | None:
    """A one-time code: exactly 6 digits by the `spoken_digits` rules (no MRN prefix), else None."""
    digits = _parse_digits(text, allow_prefix=False)
    return digits if digits is not None and len(digits) == _CODE_LENGTH else None


# --------------------------------------------------------------------------------------------
# Dates
# --------------------------------------------------------------------------------------------
def _small(toks: list[str]) -> int | None:
    """A number 0-99: one or two digits, one number word, or English tens + unit."""
    if len(toks) == 1:
        tok = toks[0]
        if _is_digits(tok) and len(tok) <= 2:
            return int(tok)
        return _SMALL_ONE_TOKEN.get(tok)
    if len(toks) == 2 and toks[0] in _EN_TENS and toks[1] in _EN_UNITS:
        return _EN_TENS[toks[0]] + _EN_UNITS[toks[1]]
    return None


def _day(toks: list[str]) -> int | None:
    value: int | None = None
    if len(toks) == 1:
        tok = toks[0]
        value = _small(toks)
        if value is None:
            value = _EN_ORD_UNITS.get(tok, _EN_ORD_OTHER.get(tok))
    elif len(toks) == 2:
        a, b = toks
        if _is_digits(a) and len(a) <= 2 and b in _ORD_SUFFIXES:
            value = int(a)
        elif a in _EN_TENS and (b in _EN_UNITS or b in _EN_ORD_UNITS):
            value = _EN_TENS[a] + _EN_UNITS.get(b, _EN_ORD_UNITS.get(b, 0))
    return value if value is not None and 1 <= value <= 31 else None


def _year(toks: list[str]) -> int | None:
    results: set[int] = set()
    if len(toks) == 1 and _is_digits(toks[0]) and len(toks[0]) == 4:
        results.add(int(toks[0]))
    for idx, tok in enumerate(toks):
        if tok in _HUNDRED or tok in _THOUSAND:
            head = _small(toks[:idx])
            tail_toks = toks[idx + 1 :]
            tail = 0 if not tail_toks else _small(tail_toks)
            if head is None or tail is None:
                continue
            if tok in _HUNDRED and head in (19, 20):
                results.add(head * 100 + tail)
            elif tok in _THOUSAND and head == 2:
                results.add(2000 + tail)
    # "nineteen eighty five", "nineteen oh five", "twenty twenty"
    for k in range(1, len(toks)):
        head = _small(toks[:k])
        if head not in (19, 20):
            continue
        rest = toks[k:]
        if len(rest) == 2 and rest[0] in _ZERO_OH:
            unit = _small(rest[1:])
            if unit is not None and 1 <= unit <= 9:
                results.add(head * 100 + unit)
        else:
            tail = _small(rest)
            if tail is not None and 10 <= tail <= 99:
                results.add(head * 100 + tail)
    return results.pop() if len(results) == 1 else None


def _valid(y: int, m: int, d: int, today: datetime.date) -> datetime.date | None:
    if y < _MIN_YEAR:
        return None
    try:
        value = datetime.date(y, m, d)
    except ValueError:
        return None
    return value if value <= today else None


def spoken_date(text: str, *, today: datetime.date | None = None) -> datetime.date | None:
    """A date of birth, or None.

    Numeric forms are day-first (Pakistan convention) unless they start with a 4-digit year
    (ISO). Word forms: "<day> <month> <year>" or "<month> <day> <year>" with English,
    Roman Urdu or Urdu-script numbers and month names. Invalid, future (after `today`, default
    the local date) or pre-1900 dates -> None. Any word outside the closed vocabulary -> None.
    """
    today = today or datetime.date.today()
    toks = [t for t in _tokens(text) if t not in _DATE_FILLERS]
    month_at = [i for i, t in enumerate(toks) if t in _MONTHS]
    if not month_at:
        if len(toks) != 3 or not all(_is_digits(t) for t in toks):
            return None
        a, b, c = toks
        if len(a) == 4 and len(b) <= 2 and len(c) <= 2:
            return _valid(int(a), int(b), int(c), today)
        if len(c) == 4 and len(a) <= 2 and len(b) <= 2:
            return _valid(int(c), int(b), int(a), today)
        return None
    if len(month_at) != 1:
        return None
    i = month_at[0]
    month = _MONTHS[toks[i]]
    before, after = toks[:i], toks[i + 1 :]
    found: set[tuple[int, int]] = set()
    if before:
        day, year = _day(before), _year(after)
        if day is not None and year is not None:
            found.add((year, day))
    else:
        for k in range(1, len(after)):
            day, year = _day(after[:k]), _year(after[k:])
            if day is not None and year is not None:
                found.add((year, day))
    if len(found) != 1:
        return None
    year, day = found.pop()
    return _valid(year, month, day, today)
