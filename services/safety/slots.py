"""Typed template slots (CLAUDE.md rule 1; H04-C1, H04-C2; ADR 0013 §6).

The slot type set is CLOSED and contains no free-text type; the database keeps the same list
(clinic.slot_types(), CHECKed on every template version). A slot value must be a verified
`services.safety.provenance.SystemSlot`, which only DB lookups, configuration readers,
validated date/time parsers and the OTP generator can create. Patient text has its own type
(`PatientText`) with no conversion path.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from services.safety.config import SafetyConfig
from services.safety.formulary import canonical_latin_names, urdu_for
from services.safety.provenance import PatientText, SystemSlot


class SlotError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


_EN_DIGITS = "zero one two three four five six seven eight nine".split()
_UR_TTS_DIGITS = "सिफ़र एक दो तीन चार पाँच छह सात आठ नौ".split()
_EN_DAYS = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
_UR_DAYS = "پیر منگل بدھ جمعرات جمعہ ہفتہ اتوار".split()
_UR_TTS_DAYS = "पीर मंगल बुध जुमेरात जुमा हफ़्ता इतवार".split()
_EN_MONTHS = (
    "January February March April May June July August September October November December"
).split()
_UR_MONTHS = "جنوری فروری مارچ اپریل مئی جون جولائی اگست ستمبر اکتوبر نومبر دسمبر".split()
_UR_TTS_MONTHS = "जनवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर".split()

_PHONE = re.compile(r"^\+?[0-9]{7,15}$")
_OTP = re.compile(r"^[0-9]{6}$")
_PROVIDER = re.compile(r"^(Dr\.? )?[A-Z][A-Za-z.' -]{1,58}$")


def _digits_spoken(s: str, language: str, form: str) -> str:
    if form != "tts":
        return s
    words = _EN_DIGITS if language == "en" else _UR_TTS_DIGITS
    return " ".join(words[int(c)] for c in s if c.isdigit())


@dataclass(frozen=True)
class SlotType:
    name: str
    validate: Callable[[Any, SafetyConfig], None]
    render: Callable[[Any, str, str, SafetyConfig], str]


def _require(cond: bool, code: str) -> None:
    if not cond:
        raise SlotError(code)


def _v_emergency_number(v: Any, cfg: SafetyConfig) -> None:
    _require(isinstance(v, str) and v in cfg.emergency_numbers, "slot.emergency_number_unknown")


def _v_emergency_service(v: Any, cfg: SafetyConfig) -> None:
    _require(
        isinstance(v, str) and v in {s.key for s in cfg.emergency_services},
        "slot.emergency_service_unknown",
    )


def _v_phone(v: Any, cfg: SafetyConfig) -> None:
    _require(isinstance(v, str) and bool(_PHONE.match(v)), "slot.phone_invalid")


def _v_clinic(v: Any, cfg: SafetyConfig) -> None:
    _require(v == "clinic", "slot.clinic_name_unknown")


def _v_otp(v: Any, cfg: SafetyConfig) -> None:
    _require(isinstance(v, str) and bool(_OTP.match(v)), "slot.otp_invalid")


def _v_provider(v: Any, cfg: SafetyConfig) -> None:
    _require(isinstance(v, str) and bool(_PROVIDER.match(v)), "slot.provider_invalid")


def _v_date(v: Any, cfg: SafetyConfig) -> None:
    _require(isinstance(v, dt.date) and not isinstance(v, dt.datetime), "slot.date_invalid")


def _v_time(v: Any, cfg: SafetyConfig) -> None:
    _require(isinstance(v, dt.time), "slot.time_invalid")


def _v_drug_name(v: Any, cfg: SafetyConfig) -> None:
    # Exactly a canonical formulary Latin name (ADR 0029 §7). The value is minted only by
    # provenance.formulary_drug_slot (a formulary lookup); this re-checks it at the gate.
    _require(type(v) is str and v in canonical_latin_names(), "slot.drug_name_not_in_formulary")


def _r_drug_name(v: str, language: str, form: str, cfg: SafetyConfig) -> str:
    # UR display: the formulary's own Urdu-script surface; UR TTS: the Latin name (the formulary
    # has no Devanagari; listening check pending). EN: the Latin name.
    if language == "ur" and form == "display":
        return urdu_for(v) or v
    return v


def _r_date(v: dt.date, language: str, form: str, cfg: SafetyConfig) -> str:
    wd, m = v.weekday(), v.month - 1
    if language == "en":
        return f"{_EN_DAYS[wd]} {v.day} {_EN_MONTHS[m]} {v.year}"
    if form == "tts":
        return f"{_UR_TTS_DAYS[wd]} {v.day} {_UR_TTS_MONTHS[m]} {v.year}"
    return f"{_UR_DAYS[wd]} {v.day} {_UR_MONTHS[m]} {v.year}"


def _r_time(v: dt.time, language: str, form: str, cfg: SafetyConfig) -> str:
    if language == "en":
        h = v.hour % 12 or 12
        return f"{h}:{v.minute:02d} {'AM' if v.hour < 12 else 'PM'}"
    return f"{v.hour}:{v.minute:02d}"


SLOT_TYPES: dict[str, SlotType] = {
    "emergency_number": SlotType(
        "emergency_number", _v_emergency_number, lambda v, lang, f, c: _digits_spoken(v, lang, f)
    ),
    "emergency_service": SlotType(
        "emergency_service",
        _v_emergency_service,
        lambda v, lang, f, c: c.service(v).name.render(lang, f),
    ),
    "phone_number": SlotType(
        "phone_number", _v_phone, lambda v, lang, f, c: _digits_spoken(v, lang, f)
    ),
    "clinic_name": SlotType(
        "clinic_name", _v_clinic, lambda v, lang, f, c: c.clinic_name.render(lang, f)
    ),
    "otp_code": SlotType("otp_code", _v_otp, lambda v, lang, f, c: _digits_spoken(v, lang, f)),
    # Provider display names come from the providers table (Latin). Speech forms: Phase 7.
    "provider_name": SlotType("provider_name", _v_provider, lambda v, lang, f, c: v),
    "date": SlotType("date", _v_date, _r_date),
    "time": SlotType("time", _v_time, _r_time),
    # ONE template only (voice.drug_readback; enforced in the database, migration 0017) and the
    # gate's narrow drug-name exception covers exactly that template + this type (ADR 0029 §7).
    "drug_name": SlotType("drug_name", _v_drug_name, _r_drug_name),
}
# H04-C2: no free-text type may ever be added to this set.
FORBIDDEN_TYPE_NAMES = frozenset({"text", "str", "string", "free_text", "freetext", "any", "raw"})
if FORBIDDEN_TYPE_NAMES & SLOT_TYPES.keys():
    raise RuntimeError("a free-text slot type was added to SLOT_TYPES (H04-C2)")


def check_slot(declared_type: str, sv: object, cfg: SafetyConfig) -> None:
    """Raise SlotError unless `sv` is a verified SystemSlot of the declared, allowlisted type."""
    _require(not isinstance(sv, PatientText), "slot.patient_text")
    if type(sv) is not SystemSlot:
        raise SlotError("slot.not_system_provenance")
    _require(sv.verify(), "slot.provenance_tampered")
    _require(declared_type in SLOT_TYPES, "slot.type_unknown")
    _require(sv.type == declared_type, "slot.type_mismatch")
    SLOT_TYPES[declared_type].validate(sv.value, cfg)
