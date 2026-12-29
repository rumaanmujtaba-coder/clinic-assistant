"""Deterministic date and time parser for English, Roman Urdu, Urdu script and Devanagari
(Phase 8 item 4, ADR 0024 §5). No model.

    parse_when(text, today) -> When(date | None, time | None)

- Relative days: today / aaj / آج / आज; tomorrow / kal / کل / कल (booking context: tomorrow);
  day after tomorrow / parson / پرسوں / परसों.
- Weekday names in every script and common spellings / short forms (Monday / mon / peer / pir /
  somwar / somwaar / پیر / سوموار / सोमवार ... sanichar / سنیچر / शनिवार ...): the next such day
  AFTER today, with or without "ko / کو / को", "ke din / کے دن / के दिन", "wale din". ہفتہ /
  hafta (also "week") is Saturday only with "ko" / "کو", "ke din" / "کے دن" / "wale din" or a
  day number next to it; "agle / is / ek / do hafte" (a week) gives no date. پیر / peer before
  "mein / میں / पर" is the foot, not Monday (when-v2).
- Day + month ("9 December", "نو دسمبر", "Bais August", "the 22nd"): this year, or next year if
  the day has passed. A date with a year earlier than this year is a date of birth and ignored.
- Times: "11:15", "9 am", "5:40 pm", "gyarah baje", "گیارہ بجے", "saade das" (10:30), "sawa"
  (+15), "paune" (-15), "dhai" (2:30), "dedh" (1:30), "subah / dopahar / shaam / raat" (and
  Urdu script / Devanagari) set the half of the day; a bare hour 1-6 means afternoon (clinic
  hours).
- Urdu (۰-۹) and Devanagari (०-९) digits fold to ASCII.
- Two different dates, or two different times, in one message (e.g. "mangal ya budh") are
  ambiguous: that value is None. The parser never guesses between candidates.

The output is a closed value (a `datetime.date` / `datetime.time`) used only to FILTER database
queries; it is never rendered into a patient message (rule 1, H04).
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from dataclasses import dataclass

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩०१२३४५६७८९", "0123456789" * 3)

# 1..31 in Roman Urdu (several spellings), Urdu script and Devanagari; EN words and ordinals.
_NUM_WORDS: dict[int, tuple[str, ...]] = {
    1: ("ek", "aik", "ایک", "एक", "one", "first"),
    2: ("do", "دو", "दो", "two", "second"),
    3: ("teen", "tin", "تین", "तीन", "three", "third"),
    4: ("char", "chaar", "چار", "चार", "four", "fourth"),
    5: ("panch", "paanch", "پانچ", "पांच", "पाँच", "five", "fifth"),
    6: ("chhe", "chay", "che", "chah", "چھ", "छह", "छे", "six", "sixth"),
    7: ("saat", "سات", "सात", "seven", "seventh"),
    8: ("aath", "آٹھ", "आठ", "eight", "eighth"),
    9: ("nau", "no", "نو", "नौ", "nine", "ninth"),
    10: ("das", "دس", "दस", "ten", "tenth"),
    11: ("gyarah", "gyara", "giyara", "giyarah", "گیارہ", "ग्यारह", "eleven", "eleventh"),
    12: ("barah", "bara", "baara", "baarah", "بارہ", "बारह", "twelve", "twelfth"),
    13: ("terah", "tera", "تیرہ", "तेरह", "thirteen", "thirteenth"),
    14: ("chaudah", "chauda", "چودہ", "चौदह", "fourteen", "fourteenth"),
    15: ("pandrah", "pandra", "پندرہ", "पंद्रह", "fifteen", "fifteenth"),
    16: ("solah", "sola", "سولہ", "सोलह", "sixteen", "sixteenth"),
    17: ("satrah", "satra", "سترہ", "सत्रह", "seventeen", "seventeenth"),
    18: ("atharah", "athara", "اٹھارہ", "अठारह", "eighteen", "eighteenth"),
    19: ("unnees", "unees", "انیس", "उन्नीस", "nineteen", "nineteenth"),
    20: ("bees", "بیس", "बीस", "twenty", "twentieth"),
    21: ("ikkees", "ikees", "اکیس", "इक्कीस", "twenty-one", "twenty-first"),
    22: ("bais", "baees", "bayees", "بائیس", "बाईस", "twenty-two", "twenty-second"),
    23: ("teis", "taees", "تئیس", "तेईस", "twenty-three", "twenty-third"),
    24: ("chaubees", "chobees", "چوبیس", "चौबीस", "twenty-four", "twenty-fourth"),
    25: ("pachees", "pachchees", "پچیس", "पच्चीस", "twenty-five", "twenty-fifth"),
    26: ("chhabbees", "chabbees", "چھبیس", "छब्बीस", "twenty-six", "twenty-sixth"),
    27: ("sattais", "sattaees", "ستائیس", "सत्ताईस", "twenty-seven", "twenty-seventh"),
    28: ("atthais", "athaees", "اٹھائیس", "अट्ठाईस", "twenty-eight", "twenty-eighth"),
    29: ("untees", "انتیس", "उनतीस", "twenty-nine", "twenty-ninth"),
    30: ("tees", "تیس", "तीस", "thirty", "thirtieth"),
    31: ("iktees", "اکتیس", "इकतीस", "thirty-one", "thirty-first"),
}
_WORD_NUM = {w: n for n, ws in _NUM_WORDS.items() for w in ws}

_MONTHS: dict[int, tuple[str, ...]] = {
    1: ("january", "jan", "جنوری", "जनवरी"),
    2: ("february", "feb", "فروری", "फ़रवरी", "फरवरी"),
    3: ("march", "mar", "مارچ", "मार्च"),
    4: ("april", "apr", "اپریل", "अप्रैल"),
    5: ("may", "مئی", "मई"),
    6: ("june", "jun", "جون", "जून"),
    7: ("july", "jul", "جولائی", "जुलाई"),
    8: ("august", "aug", "اگست", "अगस्त"),
    9: ("september", "sep", "sept", "ستمبر", "सितंबर", "सितम्बर"),
    10: ("october", "oct", "اکتوبر", "अक्टूबर"),
    11: ("november", "nov", "نومبر", "नवंबर", "नवम्बर"),
    12: ("december", "dec", "دسمبر", "दिसंबर", "दिसम्बर"),
}
_MONTH = {w: m for m, ws in _MONTHS.items() for w in ws}

# Monday = 0. Every script and the common spellings / short forms (when-v2, owner follow-up
# 2026-12-07 item 4). "hafta / ہفتہ / हफ़्ता" (Saturday, also "week") is handled separately.
_WEEKDAYS: dict[int, tuple[str, ...]] = {
    0: ("monday", "mon", "peer", "pir", "somwar", "somvar", "somwaar", "somvaar", "somwār",
        "پیر", "سوموار", "سوموار", "सोमवार", "पीर", "सोम"),
    1: ("tuesday", "tue", "tues", "mangal", "mangalwar", "mangalwaar", "mangalvar",
        "منگل", "منگلوار", "मंगल", "मंगलवार"),
    2: ("wednesday", "wed", "weds", "budh", "budhwar", "budhwaar", "budhvar", "بدھ",
        "بدھوار", "बुध", "बुधवार"),
    3: ("thursday", "thu", "thur", "thurs", "jumerat", "jumeraat", "jumairat", "jumayrat",
        "jumaraat", "jumarat", "veervar", "virvar", "guruvar", "جمعرات", "جمعرات", "जुमेरात",
        "जुमेरात", "गुरुवार", "गुरूवार", "बृहस्पतिवार", "वीरवार"),
    4: ("friday", "fri", "juma", "jumma", "jummah", "jumah", "jumay", "jumme", "jume", "jummay",
        "shukarwar", "shukravar", "جمعہ", "جمعے", "جمعه", "जुमा", "जुम्मा", "जुम्मे", "शुक्रवार"),
    5: ("saturday", "sat", "shaniwar", "shanivar", "sanichar", "sanichar", "sanichchar",
        "سنیچر", "शनिवार", "शनिचर", "सनीचर"),
    6: ("sunday", "sun", "itwar", "itwaar", "itvar", "itvaar", "aitwar", "aitwaar", "atwar",
        "ravivar", "اتوار", "इतवार", "एतवार", "रविवार"),
}  # fmt: skip
_WEEKDAY = {w: d for d, ws in _WEEKDAYS.items() for w in ws}
_SATURDAY_AMBIGUOUS = {"hafta", "hafte", "haftay", "ہفتہ", "ہفتے", "हफ़्ता",
                       "हफ्ता", "हफ़्ते", "हफ्ते"}  # fmt: skip
_NEXT_WEEK_MARKERS = {"agle", "agla", "aglay", "اگلے", "اگلا", "अगले", "next", "is", "iss",
                      "اس", "इस", "pichle", "پچھلے", "पिछले", "ek", "aik", "ایک", "एक", "do",
                      "دو", "दो", "this", "last", "har", "ہر", "हर"}  # fmt: skip
# "… ke din / کے دن / के दिन", "… wale din", "… ke roz": "on that day" (Saturday for hafta).
_OF = {"ke", "kay", "کے", "के", "wale", "walay", "wala", "والے", "वाले"}
_DAY = {"din", "دن", "दिन", "roz", "روز", "रोज़", "रोज"}
# A weekday word that is also a common noun: پیر / peer / pir is also "foot"; it is a day only
# when not followed by a locative ("پیر میں درد" = pain in the foot).
_FOOT = {"پیر", "peer", "pir", "पीर"}
_LOCATIVE = {"mein", "main", "me", "میں", "में", "par", "پر", "पर", "pe", "پہ", "पे"}
_KO = {"ko", "کو", "को"}

_RELATIVE = {
    0: ("today", "aaj", "aj", "آج", "आज"),
    1: ("tomorrow", "kal", "کل", "कल"),
    2: ("parson", "parsun", "parso", "پرسوں", "परसों"),
}
_REL = {w: d for d, ws in _RELATIVE.items() for w in ws}

_PERIODS = {
    "am": "am",
    "a.m.": "am",
    "morning": "am",
    "subah": "am",
    "subha": "am",
    "sobah": "am",
    "صبح": "am",
    "सुबह": "am",
    "pm": "pm",
    "p.m.": "pm",
    "afternoon": "noon",
    "dopahar": "noon",
    "dopehar": "noon",
    "دوپہر": "noon",
    "दोपहर": "noon",
    "evening": "pm",
    "shaam": "pm",
    "sham": "pm",
    "شام": "pm",
    "शाम": "pm",
    "night": "night",
    "raat": "night",
    "رات": "night",
    "रात": "night",
}
_HOUR_MARKERS = {"baje", "bajay", "bje", "بجے", "बजे", "oclock", "o'clock"}
_FRACTIONS = {
    **{w: 30 for w in ("saade", "sade", "saarhe", "sarhe", "ساڑھے", "साढ़े")},
    **{w: 15 for w in ("sawa", "sawaa", "سوا", "सवा")},
    **{w: -15 for w in ("paune", "pone", "پونے", "पौने")},
}
_SPECIAL_TIMES = {
    "dhai": (2, 30),
    "dhaai": (2, 30),
    "ڈھائی": (2, 30),
    "ढाई": (2, 30),
    "dedh": (1, 30),
    "ڈیڑھ": (1, 30),
    "डेढ़": (1, 30),
}

# Words keep their combining marks (Devanagari vowel signs are not `\w`), so split on space,
# digits and punctuation (incl. Urdu ، ۔ ؟ and the danda) instead.
_TOKEN = re.compile(r"\d{1,2}:\d{2}|\d+(?:st|nd|rd|th)?|[^\s\d.,:;!?؟،۔।()\"'…]+", re.UNICODE)


@dataclass(frozen=True)
class When:
    date: dt.date | None = None
    time: dt.time | None = None


def _tokens(text: str) -> list[str]:
    t = unicodedata.normalize("NFC", text).translate(_DIGITS).lower()
    t = t.replace("a.m.", " am ").replace("p.m.", " pm ").replace("o'clock", " oclock ")
    t = t.replace("day after tomorrow", " parson ")
    # Split glued forms like "5pm", "9am".
    t = re.sub(r"(\d)(am|pm)\b", r"\1 \2", t)
    return _TOKEN.findall(t)


def _num(tok: str) -> int | None:
    if tok.isdigit():
        return int(tok)
    m = re.fullmatch(r"(\d+)(st|nd|rd|th)", tok)
    if m:
        return int(m.group(1))
    return _WORD_NUM.get(tok)


def _next_weekday(today: dt.date, wd: int) -> dt.date:
    ahead = (wd - today.weekday()) % 7 or 7
    return today + dt.timedelta(days=ahead)


def _day_month(day: int, month: int, year: int | None, today: dt.date) -> dt.date | None:
    if year is not None and year < today.year:
        return None  # a past year: a date of birth, not an appointment day
    y = year or today.year
    try:
        d = dt.date(y, month, day)
    except ValueError:
        return None
    if year is None and d < today:
        try:
            d = dt.date(y + 1, month, day)
        except ValueError:
            return None
    return d


def _year_after(toks: list[str], i: int) -> tuple[int | None, bool]:
    """A year right after a month: digits (1990, 2026) or a spelled year ("unnees sau nawway",
    "انیس سو نوے", "nineteen forty-eight"). Returns (year if it is digits, saw_any_year)."""
    if i < len(toks) and toks[i].isdigit() and len(toks[i]) == 4:
        return int(toks[i]), True
    spelled = {
        "unnees",
        "unees",
        "انیس",
        "उन्नीस",
        "nineteen",
        "do",
        "دو",
        "two",
        "hazar",
        "hazaar",
        "ہزار",
        "हज़ार",
        "thousand",
    }
    if i < len(toks) and toks[i] in spelled:
        return None, True  # spelled year: a DOB-style year we cannot use; reported as "a year"
    return None, False


def _dates(toks: list[str], today: dt.date) -> list[dt.date]:
    """Explicit day+month dates win over a weekday name in the same message ("Wednesday 9
    December" is one date)."""
    explicit, named = _dates_split(toks, today)
    return explicit or named


def _dates_split(toks: list[str], today: dt.date) -> tuple[list[dt.date], list[dt.date]]:
    out: list[dt.date] = []
    named: list[dt.date] = []
    n = len(toks)
    for i, tok in enumerate(toks):
        if tok in _REL:
            named.append(today + dt.timedelta(days=_REL[tok]))
        elif tok in _WEEKDAY:
            nxt = toks[i + 1] if i + 1 < n else ""
            if tok in _FOOT and nxt in _LOCATIVE:
                continue  # "pair/peer mein dard": the foot, not Monday
            named.append(_next_weekday(today, _WEEKDAY[tok]))
        elif tok in _SATURDAY_AMBIGUOUS:
            prev = toks[i - 1] if i else ""
            nxt = toks[i + 1] if i + 1 < n else ""
            nxt2 = toks[i + 2] if i + 2 < n else ""
            if prev in _NEXT_WEEK_MARKERS or (prev.isdigit() and nxt not in _KO):
                continue  # "next week", "this week", "one week", "2 hafte": no date
            if (
                nxt in _KO
                or (nxt in _OF and nxt2 in _DAY)
                or (nxt and _num(nxt) is not None and i + 2 < n and toks[i + 2] in _MONTH)
            ):
                named.append(_next_weekday(today, 5))
        elif tok in _MONTH:
            month = _MONTH[tok]
            day = None
            # "9 December", "نو دسمبر", "Bais August", "the ninth of April"
            for j in (i - 1, i - 2):
                if j >= 0 and toks[j] not in ("of",):
                    v = _num(toks[j])
                    if v is not None and 1 <= v <= 31:
                        day = v
                        break
            if day is None and i + 1 < n:  # "December 9"
                v = _num(toks[i + 1])
                if (
                    v is not None
                    and 1 <= v <= 31
                    and not (toks[i + 1].isdigit() and len(toks[i + 1]) == 4)
                ):
                    day = v
            if day is None:
                continue
            year, saw_year = _year_after(toks, i + 1)
            if saw_year and year is None:
                continue  # a spelled year: a date of birth
            d = _day_month(day, month, year, today)
            if d is not None:
                out.append(d)
        else:
            m = re.fullmatch(r"(\d+)(st|nd|rd|th)", tok)
            if m and not any(t in _MONTH for t in toks[i + 1 : i + 3]):
                # "the 22nd" with no month: this month, or next month if it has passed
                day = int(m.group(1))
                for mo in (today.month, today.month % 12 + 1):
                    y = today.year + (1 if mo < today.month else 0)
                    try:
                        d = dt.date(y, mo, day)
                    except ValueError:
                        continue
                    if d >= today:
                        out.append(d)
                        break
    return out, named


def _apply_period(h: int, period: str | None) -> int:
    if period == "am":
        return 0 if h == 12 else h
    if period == "noon":
        return h if h >= 11 else h + 12
    if period in ("pm", "night"):
        return h if h >= 12 else h + 12
    return h + 12 if 1 <= h <= 6 else h  # bare hour: clinic hours (1-6 means afternoon)


def _times(toks: list[str]) -> list[dt.time]:
    out: list[dt.time] = []
    n = len(toks)
    period_anywhere = next((_PERIODS[t] for t in toks if t in _PERIODS), None)
    used: set[int] = set()
    for i, tok in enumerate(toks):
        if i in used:
            continue
        h = m = None
        if re.fullmatch(r"\d{1,2}:\d{2}", tok):
            h, m = (int(x) for x in tok.split(":"))
            used.add(i)
        elif tok in _SPECIAL_TIMES:
            h, m = _SPECIAL_TIMES[tok]
        elif tok in _FRACTIONS and i + 1 < n and _num(toks[i + 1]) is not None:
            base = _num(toks[i + 1])
            if base is None or not 1 <= base <= 12:
                continue
            delta = _FRACTIONS[tok]
            h, m = (base - 1, 45) if delta < 0 else (base, delta)
            used.add(i + 1)
        else:
            v = _num(tok)
            nxt = toks[i + 1] if i + 1 < n else ""
            if v is not None and 1 <= v <= 12 and (nxt in _HOUR_MARKERS or nxt in ("am", "pm")):
                h, m = v, 0
            else:
                continue
        if h is None or m is None or not (0 <= h <= 23 and 0 <= m <= 59):
            continue
        # The period word closest before or after this time, else any in the message.
        period = None
        for j in (i + 1, i + 2, i - 1, i - 2, i - 3):
            if 0 <= j < n and toks[j] in _PERIODS:
                period = _PERIODS[toks[j]]
                break
        period = period or period_anywhere
        if h <= 12:
            h = _apply_period(h, period)
        out.append(dt.time(h % 24, m))
    return out


def relative_day(text: str) -> int | None:
    """0 / 1 / 2 if exactly one of today / tomorrow / parson is said, else None (ADR 0041)."""
    found = {_REL[t] for t in _tokens(text or "") if t in _REL}
    return found.pop() if len(found) == 1 else None


def weekday_in(text: str) -> int | None:
    """0 (Monday) .. 6 if exactly one weekday word is said, else None (ADR 0041)."""
    found = {_WEEKDAY[t] for t in _tokens(text or "") if t in _WEEKDAY}
    return found.pop() if len(found) == 1 else None


def parse_when(text: str, today: dt.date) -> When:
    """One message -> at most one date and one time; ambiguity gives None (never a guess)."""
    if not isinstance(text, str) or not text.strip():
        return When()
    toks = _tokens(text)
    if any(t in ("ya", "یا", "या", "or") for t in toks):
        # "mangal ya budh", "10 or 11": alternatives are a question, not a choice
        dates = set(_dates(toks, today))
        times = set(_times(toks))
        if sum(1 for t in toks if _num(t) is not None or re.fullmatch(r"\d{1,2}:\d{2}", t)) > 1:
            times = set()  # "10 or 11 am": two candidates, one may lack its marker
        return When(
            next(iter(dates)) if len(dates) == 1 else None,
            next(iter(times)) if len(times) == 1 else None,
        )
    dates = list(dict.fromkeys(_dates(toks, today)))
    times = list(dict.fromkeys(_times(toks)))
    return When(dates[0] if len(dates) == 1 else None, times[0] if len(times) == 1 else None)
