"""Everyday words for kinds of doctor -> the clinic's specialty code (ADR 0041 §1). English, Urdu
script, Roman Urdu and the Devanagari the ASR sometimes writes. Deterministic; used for bookings
only, after the turn's safety checks. Exactly one kind named -> that code; none or several ->
None (the understanding call's own value stands, or the caller is asked).

"جلد" is both "skin" (jild) and "soon" (jald): it counts as skin only where a kind of doctor is
being named ("جلد کا ڈاکٹر", "امراض جلد", or the word alone)."""

from __future__ import annotations

import re
import unicodedata

_WORDS: dict[str, tuple[str, ...]] = {
    "dermatology": (
        "skin", "dermatologist", "dermatology", "jild", "jildi amraz", "jild ka", "derma",
        "ڈرماٹولوجسٹ", "ڈرمیٹولوجسٹ", "سکن", "اسکن", "جلدی امراض", "امراض جلد", "स्किन", "जिल्द",
        "त्वचा"),
    "gynaecology": (
        "gynaecologist", "gynecologist", "gynaecology", "gynecology", "gynae", "gyne", "gynie",
        "women", "womens", "women s", "womans", "lady doctor", "ladies doctor", "khawateen",
        "khwateen", "zanana", "aurton", "auraton", "گائنی", "گائناکالوجسٹ", "گائنا", "خواتین",
        "زنانہ", "عورتوں", "لیڈی ڈاکٹر", "लेडी डॉक्टर", "ख़वातीन", "ज़नाना", "गायनी"),
    "paediatrics": (
        "paediatrician", "pediatrician", "paediatrics", "pediatrics", "children", "childrens",
        "children s", "child", "child s", "childs", "kids", "kid s", "baby", "bachon", "bacchon",
        "bachoon", "bache", "bachay", "bacha", "bachi", "بچوں", "بچے", "بچہ", "بچی",
        "چائلڈ اسپیشلسٹ", "बच्चों", "बच्चे"),
    "cardiology": (
        "cardiologist", "cardiology", "cardiac", "heart", "dil", "دل", "امراض قلب", "قلب",
        "کارڈیالوجسٹ", "ہارٹ", "दिल", "हार्ट"),
    "ent": (
        "ent", "e n t", "ear", "ears", "nose", "throat", "kaan", "naak", "gala", "galay", "gale",
        "کان", "ناک", "گلا", "گلے", "ای این ٹی", "कान", "नाक", "गला", "गले", "ईएनटी"),
    "ophthalmology": (
        "ophthalmologist", "ophthalmology", "eye", "eyes", "optician", "aankh", "ankh", "aankhon",
        "ankhon", "aankhen", "ankhen", "nazar", "آنکھ", "آنکھوں", "آنکھیں", "امراض چشم", "आँख",
        "आँखों", "आंख", "आंखों"),
    "orthopaedics": (
        "orthopaedic", "orthopedic", "orthopaedics", "orthopedics", "ortho", "bone", "bones",
        "joint", "joints", "haddi", "haddiyon", "haddion", "jodon", "joron", "ہڈی", "ہڈیوں",
        "جوڑوں", "آرتھوپیڈک", "हड्डी", "हड्डियों", "जोड़ों"),
    "psychiatry": (
        "psychiatrist", "psychiatry", "mental health", "zehni", "nafsiyati", "ذہنی", "نفسیاتی",
        "نفسیات", "سائیکاٹرسٹ"),
    "endocrinology": (
        "endocrinologist", "endocrinology", "diabetes", "sugar", "hormone", "hormones", "شوگر",
        "ذیابیطس", "ہارمون", "ہارمونز", "शुगर"),
    "internal_medicine": (
        "internal medicine", "medicine specialist", "medical specialist", "میڈیسن کے ڈاکٹر",
        "میڈیسن اسپیشلسٹ", "انٹرنل میڈیسن"),
    "general_practice": (
        "gp", "g p", "general doctor", "general physician", "family doctor", "general practice",
        "aam doctor", "جنرل ڈاکٹر", "جنرل فزیشن", "عام ڈاکٹر", "फ़ैमिली डॉक्टर", "जनरल डॉक्टर"),
}  # fmt: skip
CODES = tuple(_WORDS)
_ARABIC = str.maketrans({"ي": "ی", "ى": "ی", "ك": "ک", "ه": "ہ", "ۂ": "ہ", "ة": "ہ"})
# ZWNJ / ZWJ and Arabic vowel marks are dropped
_DROP = re.compile(r"[\u200b-\u200f\u064b-\u0652\u0670]")


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFC", text or "").casefold().translate(_ARABIC)
    t = re.sub(r"[.,!?؟۔،\"'“”‘’\-…/]", " ", _DROP.sub("", t))
    return re.sub(r"\s+", " ", t).strip()


_TERMS = tuple((code, f" {_fold(w)} ") for code, ws in _WORDS.items() for w in ws)
_JILD = re.compile(r"^جلد$|(?<!\S)جلد (?:ڈاکٹر|اسپیشلسٹ|(?:کا|کے|کی) (?:\S+ )?"
                   r"(?:ڈاکٹر|ماہر|اسپیشلسٹ|معالج|شعبہ|شعبے))(?!\S)")  # fmt: skip


def specialties_in(text: str) -> set[str]:
    t = _fold(text)
    padded = f" {t} "
    found = {code for code, w in _TERMS if w in padded}
    if _JILD.search(t):
        found.add("dermatology")
    return found


def specialty_in(text: str) -> str | None:
    """The ONE kind of doctor the caller's words name, else None."""
    found = specialties_in(text)
    return found.pop() if len(found) == 1 else None
