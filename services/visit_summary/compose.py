"""The fixed structure of an after-visit summary, in English and Urdu (ADR 0034 §2).

Order: heading; visit date and clinician; what was arranged (tests ordered, as neutral KINDS,
referrals BY SPECIALTY, approved follow-ups, the next booked appointment); next steps (the model's
administrative steps, or a fixed fallback line); the safety-net line (approved template
`avs.safety_net`). Every date, name and item here comes from the database (`facts.py`); the
model writes only the next-step lines. Tests appear only as neutral kinds ("a blood test",
"خون کا ٹیسٹ"), never by their recorded name, which can reveal a condition (ADR 0039 §1).
"""

from __future__ import annotations

import datetime as dt

from services.safety.provenance import CLINIC_TZ
from services.visit_summary.draft import Step
from services.visit_summary.facts import VisitFacts

SAFETY_NET_KEY = "avs.safety_net"

_UR_MONTHS = (
    "جنوری",
    "فروری",
    "مارچ",
    "اپریل",
    "مئی",
    "جون",
    "جولائی",
    "اگست",
    "ستمبر",
    "اکتوبر",
    "نومبر",
    "دسمبر",
)

SPECIALTY = {
    "cardiology": ("Cardiology", "امراضِ قلب (کارڈیالوجی)"),
    "orthopaedics": ("Orthopaedics", "ہڈیوں کا شعبہ (آرتھوپیڈکس)"),
    "dermatology": ("Dermatology", "جلد کا شعبہ (ڈرماٹولوجی)"),
    "ent": ("Ear, nose and throat (ENT)", "کان، ناک اور گلا (ای این ٹی)"),
    "psychiatry": ("Psychiatry", "نفسیات کا شعبہ (سائیکیٹری)"),
    "internal_medicine": ("Internal medicine", "میڈیسن کا شعبہ (انٹرنل میڈیسن)"),
    "endocrinology": ("Endocrinology", "اینڈوکرائنولوجی"),
    "gynaecology": ("Gynaecology (women's health)", "خواتین کی صحت کا شعبہ (گائناکالوجی)"),
    "paediatrics": ("Paediatrics (children)", "بچوں کا شعبہ (پیڈیاٹرکس)"),
    "ophthalmology": ("Ophthalmology (eyes)", "آنکھوں کا شعبہ (آپتھلمالوجی)"),
    "gp": ("General practice", "جنرل پریکٹس"),
}
FOLLOW_UP = {
    "review": ("Review visit", "دوبارہ معائنے کی ملاقات"),
    "test": ("Test", "ٹیسٹ"),
    "call": ("Phone call from the clinic", "کلینک کی طرف سے فون کال"),
    "other": ("Follow-up", "فالو اپ"),
}

LABELS = {
    "en": {
        "title": "After-visit summary",
        "visit": "Visit: {date} with {clinician}",
        "arranged": "What was arranged:",
        "tests": "- Tests ordered: {items}",
        "referral": "- Referral: {item}",
        "follow_up": "- {kind}: due {date}",
        "next_appt": "- Next appointment: {date} at {time} with {provider}",
        "nothing": "- No tests, referrals or follow-up were arranged.",
        "steps": "Next steps:",
        "no_steps": "- If you have questions, contact the clinic front desk.",
    },
    "ur": {
        "title": "ملاقات کے بعد کا خلاصہ",
        "visit": "ملاقات: {date}، {clinician} کے ساتھ",
        "arranged": "کیا طے ہوا:",
        "tests": "- ٹیسٹ جو لکھے گئے: {items}",
        "referral": "- ریفرل: {item}",
        "follow_up": "- {kind}: {date} تک",
        "next_appt": "- اگلی اپائنٹمنٹ: {date} کو {time} بجے، {provider} کے ساتھ",
        "nothing": "- کوئی ٹیسٹ، ریفرل یا فالو اپ طے نہیں ہوا۔",
        "steps": "اگلے اقدامات:",
        "no_steps": "- کوئی سوال ہو تو کلینک کے فرنٹ ڈیسک سے رابطہ کریں۔",
    },
}


def fmt_date(d: dt.date, lang: str) -> str:
    if lang == "ur":
        return f"{d.day} {_UR_MONTHS[d.month - 1]} {d.year}"
    return f"{d.day} {d.strftime('%B')} {d.year}"


def _specialty(s: str, lang: str) -> str:
    en, ur = SPECIALTY.get(s, (s.replace("_", " ").capitalize(), s.replace("_", " ")))
    return ur if lang == "ur" else en


def compose(f: VisitFacts, steps: list[Step], safety_net: dict[str, str], lang: str) -> str:
    """One language's full text. `safety_net`: the approved template's display form per
    language (the caller looks it up; a missing approval blocks the draft at the check)."""
    L = LABELS[lang]
    out = [
        L["title"],
        L["visit"].format(date=fmt_date(f.visit_date, lang), clinician=f.clinician_name),
    ]
    out.append(L["arranged"])
    arranged: list[str] = []
    if f.tests:
        # Neutral labels only, never the recorded test name (D-1, ADR 0039 §1).
        arranged.append(L["tests"].format(items=", ".join(f.test_labels(lang))))
    arranged += [L["referral"].format(item=_specialty(s, lang)) for _, s in f.referrals]
    for fu in f.follow_ups:
        en, ur = FOLLOW_UP.get(fu.kind, FOLLOW_UP["other"])
        arranged.append(
            L["follow_up"].format(kind=ur if lang == "ur" else en, date=fmt_date(fu.due_date, lang))
        )
    if f.next_appointment:
        local = f.next_appointment.starts_at.astimezone(CLINIC_TZ)
        arranged.append(
            L["next_appt"].format(
                date=fmt_date(local.date(), lang),
                time=local.strftime("%H:%M"),
                provider=f.next_appointment.provider_name,
            )
        )
    out += arranged or [L["nothing"]]
    out.append(L["steps"])
    out += [f"- {s.ur if lang == 'ur' else s.en}" for s in steps] or [L["no_steps"]]
    out.append(safety_net[lang])
    return "\n".join(out)
