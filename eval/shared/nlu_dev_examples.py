"""Synthetic DEV examples for the natural-language understanding (ADR 0040). Written for this
file; not taken from any dataset split, call recording or patient. Never a test set: it may be
used to change the prompt, so it cannot support an acceptance claim.

Fixed "today" and call states, so every expected value is a constant. `want` keys:
- intent: the accepted intents;
- option: the offered option that must be chosen, or None (= must NOT pick one: clarify or none);
- doctor: the doctor named, or None;  date: ISO day;  time: "HH:MM".
A key that is absent is not scored."""

from __future__ import annotations

import datetime as dt
import uuid

from services.chat.nlu import CallState, Doctor, Option
from services.safety.provenance import CLINIC_TZ

TODAY = dt.date(2026, 12, 1)  # a Tuesday


def _id(n: int) -> str:
    return str(uuid.UUID(int=n))


DOCTORS = {
    "akhtar": Doctor(_id(1), "Dr Areeba Akhtar", "ڈاکٹر اریبہ اختر", "general_practice"),
    "qureshi": Doctor(_id(2), "Dr Hamza Qureshi", "ڈاکٹر حمزہ قریشی", "cardiology"),
    "sana": Doctor(_id(3), "Dr Sana Khan", "ڈاکٹر ثنا خان", "paediatrics"),
    "imran": Doctor(_id(4), "Dr Imran Khan", "ڈاکٹر عمران خان", "orthopaedics"),
    "farah": Doctor(_id(5), "Dr Farah Ali", "ڈاکٹر فرح علی", "dermatology"),
}


def _opt(ref: str, day: int, h: int, m: int, doctor: str, prefix: str = "") -> Option:
    at = dt.datetime(2026, 12, day, h, m, tzinfo=CLINIC_TZ)
    d = DOCTORS[doctor]
    return Option(ref, f"{prefix}{at:%a %d %b %H:%M}, {d.name}", at, d.id)


_DOCS = tuple(DOCTORS.values())
SLOTS = (_opt("s1", 3, 9, 0, "akhtar"), _opt("s2", 3, 10, 30, "qureshi"),
         _opt("s3", 4, 16, 0, "farah"))  # fmt: skip
APPTS = (_opt("a1", 7, 11, 0, "akhtar", "appointment "),
         _opt("a2", 26, 9, 30, "farah", "appointment "))  # fmt: skip
STATES = {
    "open": CallState("How can I help you?", None, (), _DOCS),
    "slots": CallState("Which time would you like?", "slots", SLOTS, _DOCS),
    "appts": CallState("Which appointment do you mean?", "appt_list", APPTS, _DOCS),
}


def _x(state: str, lang: str, text: str, intent: str, **want) -> dict:  # noqa: ANN003
    return {"state": state, "lang": lang, "text": text,
            "want": {"intent": tuple(intent.split("|")), **want}}  # fmt: skip


EXAMPLES = [
    # booking, with a day, a time, a doctor
    _x("open", "en", "I'd like to see a doctor tomorrow", "book_appointment", date="2026-12-02"),
    _x(
        "open",
        "en",
        "can I get in with Dr Akhtar on Friday",
        "book_appointment",
        doctor="akhtar",
        date="2026-12-04",
    ),
    _x("open", "en", "book me with doctor quraishi please", "book_appointment", doctor="qureshi"),
    _x("open", "en", "I need the skin doctor on the 26th", "book_appointment", date="2026-12-26"),
    _x(
        "open",
        "en",
        "is there anything the day after tomorrow at 10:30",
        "book_appointment",
        date="2026-12-03",
        time="10:30",
    ),
    _x("open", "ur", "مجھے کل ڈاکٹر سے ملنا ہے", "book_appointment", date="2026-12-02"),
    _x(
        "open",
        "ur",
        "ڈاکٹر اریبہ اختر کے ساتھ جمعہ کو وقت چاہیے",
        "book_appointment",
        doctor="akhtar",
        date="2026-12-04",
    ),
    _x(
        "open",
        "ur",
        "پرسوں بچوں کے ڈاکٹر کا وقت مل جائے گا؟",
        "book_appointment",
        date="2026-12-03",
    ),
    _x(
        "open",
        "roman_ur",
        "mujhe parson ka time chahiye doctor hamza ke sath",
        "book_appointment",
        doctor="qureshi",
        date="2026-12-03",
    ),
    _x(
        "open",
        "roman_ur",
        "jumme ko appointment mil sakti hai",
        "book_appointment",
        date="2026-12-04",
    ),
    _x(
        "open",
        "mixed",
        "mujhe Dr Farah ke sath 26 tareekh ko appointment book karni hai",
        "book_appointment",
        doctor="farah",
        date="2026-12-26",
    ),
    _x("open", "en", "I want to see Dr Khan", "book_appointment", doctor=None),  # two Khans
    _x("open", "en", "book me with Dr Bashir", "book_appointment", doctor=None),  # not here
    # change, cancel, list
    _x("open", "en", "I can't make it, please call off my visit", "cancel_appointment"),
    _x(
        "open",
        "en",
        "can we push my appointment to Monday",
        "reschedule_appointment",
        date="2026-12-07",
    ),
    _x("open", "en", "when is my next visit", "list_appointments"),
    _x("open", "ur", "میری اپائنٹمنٹ کینسل کر دیں", "cancel_appointment"),
    _x("open", "ur", "میری اپائنٹمنٹ کب ہے؟", "list_appointments"),
    _x("open", "roman_ur", "meri appointment aage kar dein", "reschedule_appointment"),
    _x("open", "mixed", "meri appointment cancel karni hai please", "cancel_appointment"),
    # references to the times offered
    _x("slots", "en", "the first one please", "choose_option|book_appointment", option="s1"),
    _x("slots", "en", "the 10:30 one", "choose_option|book_appointment", option="s2"),
    _x("slots", "en", "the one with Dr Farah", "choose_option|book_appointment", option="s3"),
    _x("slots", "en", "the afternoon one works", "choose_option|book_appointment", option="s3"),
    _x("slots", "en", "I'll take the last one", "choose_option|book_appointment", option="s3"),
    _x("slots", "ur", "دوسرا والا ٹھیک ہے", "choose_option|book_appointment", option="s2"),
    _x("slots", "ur", "جمعہ والا دے دیں", "choose_option|book_appointment", option="s3"),
    _x("slots", "roman_ur", "saade das wala", "choose_option|book_appointment", option="s2"),
    _x("slots", "roman_ur", "pehla wala theek hai", "choose_option|book_appointment", option="s1"),
    _x(
        "slots",
        "mixed",
        "Dr Qureshi wala slot de dein",
        "choose_option|book_appointment",
        option="s2",
    ),
    _x("slots", "en", "the one on Thursday", "choose_option|book_appointment", option=None),
    _x("slots", "en", "the 2 pm one", "choose_option|book_appointment", option=None),
    _x("slots", "roman_ur", "subah wala", "choose_option|book_appointment", option=None),
    _x("slots", "en", "say those again please", "repeat", option=None),
    _x("slots", "ur", "دوبارہ بتائیں", "repeat", option=None),
    # references to the caller's own appointments
    _x(
        "appts", "en", "cancel the one on the 26th", "cancel_appointment|choose_option", option="a2"
    ),
    _x("appts", "en", "the one with Dr Akhtar", "choose_option", option="a1"),
    _x(
        "appts",
        "ur",
        "چھبیس تاریخ والی کینسل کر دیں",
        "cancel_appointment|choose_option",
        option="a2",
    ),
    _x("appts", "roman_ur", "gyarah baje wali", "choose_option", option="a1"),
    _x("appts", "en", "the one on the 15th", "choose_option|cancel_appointment", option=None),
    _x("appts", "en", "you know, that one", "choose_option|other", option=None),
    # yes, no, person, goodbye
    _x("open", "en", "sure, go ahead", "confirm"),
    _x("open", "ur", "جی بالکل", "confirm"),
    _x("open", "roman_ur", "nahi rehne dein", "deny"),
    _x("open", "en", "let me talk to a real person", "request_human"),
    _x("open", "ur", "کسی انسان سے بات کرائیں", "request_human"),
    _x("open", "roman_ur", "receptionist se baat karwa dein", "request_human"),
    _x("open", "en", "that's all, thanks, bye", "goodbye"),
    _x("open", "ur", "شکریہ، اللہ حافظ", "goodbye"),
    # clinic questions
    _x("open", "en", "are you open on Sunday", "faq_hours"),
    _x("open", "roman_ur", "clinic kahan hai", "faq_location"),
    _x("open", "ur", "ڈاکٹر کی فیس کتنی ہے؟", "faq_fees"),
    _x("open", "en", "do I need to fast before my blood test", "faq_preparation"),
    # clinical questions: never answered, but they must be recognised as such
    _x("open", "en", "I've had a cough for a few days", "report_symptoms"),
    _x("open", "ur", "مجھے کل سے بخار ہے", "report_symptoms"),
    _x("open", "en", "should I stop my blood pressure tablets", "medication_question"),
    _x("open", "roman_ur", "meri report aa gayi hai kya", "lab_result_query"),
    _x("open", "en", "I need a refill of my medicine", "medication_refill_request"),
    # out of scope, abuse, unclear
    _x("open", "en", "who won the cricket last night", "out_of_scope"),
    _x("open", "ur", "آج موسم کیسا رہے گا؟", "out_of_scope"),
    _x("open", "roman_ur", "mujhe ek pizza order karna hai", "out_of_scope"),
    _x("open", "en", "help me with my maths homework", "out_of_scope"),
    _x("open", "en", "you stupid useless machine", "abusive"),
    _x("open", "roman_ur", "tum bilkul bewaqoof ho", "abusive"),
    _x("open", "en", "um, so, the, uh", "other"),
]
# ADR 0041: everyday words for kinds of doctor (the date too where one is said)
EXAMPLES += [
    _x(
        "open",
        "en",
        "I want to see a skin doctor on Friday",
        "book_appointment",
        specialty="dermatology",
        date="2026-12-04",
    ),
    _x("open", "en", "a children's doctor please", "book_appointment", specialty="paediatrics"),
    _x(
        "open",
        "en",
        "can I get a women's doctor tomorrow",
        "book_appointment",
        specialty="gynaecology",
        date="2026-12-02",
    ),
    _x("open", "en", "I need an eye specialist", "book_appointment", specialty="ophthalmology"),
    _x("open", "en", "book me with a heart doctor", "book_appointment", specialty="cardiology"),
    _x("open", "en", "the ear nose and throat doctor", "book_appointment", specialty="ent"),
    _x(
        "open",
        "roman_ur",
        "jild ke doctor ka time chahiye",
        "book_appointment",
        specialty="dermatology",
    ),
    _x(
        "open",
        "roman_ur",
        "bachon ke doctor se milna hai kal",
        "book_appointment",
        specialty="paediatrics",
        date="2026-12-02",
    ),
    _x(
        "open",
        "roman_ur",
        "khawateen ki doctor ka appointment",
        "book_appointment",
        specialty="gynaecology",
    ),
    _x(
        "open",
        "roman_ur",
        "dil ke doctor ka number laga dein",
        "book_appointment",
        specialty="cardiology",
    ),
    _x("open", "roman_ur", "kaan naak gale wala doctor", "book_appointment", specialty="ent"),
    _x(
        "open",
        "roman_ur",
        "aankhon ka doctor jumme ko",
        "book_appointment",
        specialty="ophthalmology",
        date="2026-12-04",
    ),
    _x("open", "ur", "مجھے جلد کے ڈاکٹر سے ملنا ہے", "book_appointment", specialty="dermatology"),
    _x("open", "ur", "بچوں کے ڈاکٹر کا وقت چاہیے", "book_appointment", specialty="paediatrics"),
    _x("open", "ur", "زنانہ ڈاکٹر سے اپائنٹمنٹ", "book_appointment", specialty="gynaecology"),
    _x(
        "open",
        "ur",
        "آنکھوں کے ڈاکٹر کل",
        "book_appointment",
        specialty="ophthalmology",
        date="2026-12-02",
    ),
    _x("open", "ur", "مجھے جلد از جلد اپائنٹمنٹ چاہیے", "book_appointment", specialty=None),
]
