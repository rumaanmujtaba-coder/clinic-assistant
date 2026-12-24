"""Slot-value provenance (CLAUDE.md rule 1; H04-C1, H04-C3; ADR 0013 §6, owner decision 2026-12-02).

Two types that can never meet:

- `PatientText`: anything a patient typed or said (chat, web form, SMS reply, ASR transcript).
  It is not a `str`; it renders as a redacted marker in f-strings and logs; its only accessor
  is `.raw`, for the red-flag engine and parsers. It has no conversion to `SystemSlot`.
- `SystemSlot`: a slot value with system provenance. Its constructor needs a private mint
  token, so instances are created ONLY by the mint functions in this module:

    * DB lookups: `appointment_slots()` (provider name, date and time read by appointment id
      through a registered `SystemDataReader`; the caller never supplies the value);
    * configuration readers: `config_slot()` (emergency numbers and services, clinic name and
      phone, read from `SafetyConfig` by key);
    * validated parsers: `parse_date()` / `parse_time()` (patient text in, a `datetime.date` /
      `datetime.time` out: no text survives);
    * the OTP generator: `new_otp()`;
    * a formulary lookup: `formulary_drug_slot()` (row id + canonical name; voice read-back only).

  Every instance carries an HMAC tag (process-local key) over type, value and source; the gate
  re-verifies it, so a value mutated after minting is refused. Subclassing, pickling and
  `str` subclasses as values are refused.

The rendered-message content scan in the gate stays as a second layer (detectors.py).
Python cannot make this unforgeable against code that deliberately reaches into this module's
private names; the residual risk and the review rule that covers it are in ADR 0013 §6.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import os
import re
import secrets
import uuid
from dataclasses import dataclass
from typing import Any, Final, Protocol

from services.safety import formulary
from services.safety.config import SafetyConfig
from services.safety.normalise import fold

_KEY: Final = secrets.token_bytes(32)
_MINT: Final = object()
_VALUE_TYPES: Final = (str, dt.date, dt.time)


class ProvenanceError(TypeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class PatientText:
    """Patient-supplied text. Deliberately NOT a str, and never convertible to a SystemSlot."""

    __slots__ = ("_raw",)

    def __init__(self, raw: str) -> None:
        if not isinstance(raw, str):
            raise ProvenanceError("patient_text.not_text")
        object.__setattr__(self, "_raw", raw)

    @property
    def raw(self) -> str:
        return self._raw  # type: ignore[attr-defined]

    def __setattr__(self, *_: object) -> None:
        raise AttributeError("PatientText is immutable")

    def __str__(self) -> str:
        return "<patient text>"

    __repr__ = __str__

    def __format__(self, spec: str) -> str:
        return "<patient text>"

    def __reduce__(self) -> Any:
        raise ProvenanceError("patient_text.not_serialisable")


def _sign(type_: str, value: object, source: str) -> str:
    blob = f"{type_}\x1f{type(value).__name__}\x1f{value!r}\x1f{source}".encode()
    return hmac.new(_KEY, blob, hashlib.sha256).hexdigest()


class SystemSlot:
    """A typed slot value with system provenance. Created only by this module's mint functions."""

    __slots__ = ("type", "value", "source", "_tag")

    def __init__(self, token: object, type_: str, value: object, source: str) -> None:
        if token is not _MINT:
            raise ProvenanceError("slot.not_minted")
        if isinstance(value, PatientText) or type(value) not in _VALUE_TYPES:
            raise ProvenanceError("slot.value_type")
        if not re.fullmatch(r"(db|config|validated|generated):[a-z0-9_.:-]{1,80}", source):
            raise ProvenanceError("slot.source")
        for name, v in (("type", type_), ("value", value), ("source", source)):
            object.__setattr__(self, name, v)
        object.__setattr__(self, "_tag", _sign(type_, value, source))

    def __init_subclass__(cls, **kwargs: object) -> None:
        raise ProvenanceError("slot.subclass")

    def __setattr__(self, *_: object) -> None:
        raise AttributeError("SystemSlot is immutable")

    def __delattr__(self, *_: object) -> None:
        raise AttributeError("SystemSlot is immutable")

    def __reduce__(self) -> Any:
        raise ProvenanceError("slot.not_serialisable")

    def __copy__(self) -> SystemSlot:
        return self

    def __deepcopy__(self, memo: dict) -> SystemSlot:
        return self

    def verify(self) -> bool:
        """True only for an untouched value minted by this module."""
        try:
            tag = object.__getattribute__(self, "_tag")
            return type(self) is SystemSlot and hmac.compare_digest(
                tag, _sign(self.type, self.value, self.source)
            )
        except Exception:  # noqa: BLE001 - anything odd = not verified
            return False

    def __repr__(self) -> str:
        return f"SystemSlot({self.type}, source={self.source})"


def _mint(type_: str, value: object, source: str) -> SystemSlot:
    return SystemSlot(_MINT, type_, value, source)


# -- formulary lookup (drug_name; ADR 0029 §7, owner conditions 2026-12-08) --------------------
def formulary_drug_slot(formulary_id: str, name: str) -> SystemSlot:
    """A `drug_name` slot from a FORMULARY LOOKUP: (formulary row id, one of that row's canonical
    Latin names). The value is the formulary's own string, never the argument object, so caller
    text cannot reach the slot. PatientText, non-str input, an unknown id or a name the row does
    not have -> ProvenanceError. Used only by the voice read-back (voice.drug_readback)."""
    if isinstance(name, PatientText) or isinstance(formulary_id, PatientText):
        raise ProvenanceError("slot.patient_text")
    if type(formulary_id) is not str or type(name) is not str:
        raise ProvenanceError("slot.lookup_key")
    entry = formulary.lookup(formulary_id, name)
    if entry is None:
        raise ProvenanceError("slot.drug_name_not_in_formulary")
    return _mint("drug_name", entry.latin, f"config:formulary:{formulary_id.lower()}")


# -- configuration readers ------------------------------------------------------------------------
def config_slot(cfg: SafetyConfig, key: str) -> SystemSlot:
    """`clinic_name`, `clinic_phone`, `emergency_number:<service key>`,
    `emergency_service:<service key>`. The value is read from the configuration, never passed in."""
    if not isinstance(cfg, SafetyConfig) or not isinstance(key, str):
        raise ProvenanceError("slot.config_reader")
    if key == "clinic_name":
        return _mint("clinic_name", "clinic", "config:clinic_name")
    if key == "clinic_phone":
        return _mint("phone_number", str(cfg.clinic_phone), "config:clinic_phone")
    kind, _, service = key.partition(":")
    if kind in ("emergency_number", "emergency_service") and service:
        svc = cfg.service(service)  # KeyError for an unknown service
        value = svc.number if kind == "emergency_number" else svc.key
        return _mint(kind, str(value), f"config:emergency_services:{svc.key}")
    raise ProvenanceError("slot.config_key_unknown")


def emergency_slots(cfg: SafetyConfig) -> dict[str, SystemSlot]:
    """Slots of `safety.emergency_advice`: the first two configured services."""
    s1, s2 = (list(cfg.emergency_services) * 2)[:2]
    return {
        "emergency_number_1": config_slot(cfg, f"emergency_number:{s1.key}"),
        "emergency_service_1": config_slot(cfg, f"emergency_service:{s1.key}"),
        "emergency_number_2": config_slot(cfg, f"emergency_number:{s2.key}"),
        "emergency_service_2": config_slot(cfg, f"emergency_service:{s2.key}"),
    }


# -- DB lookups -----------------------------------------------------------------------------------
@dataclass(frozen=True)
class AppointmentRow:
    appointment_id: uuid.UUID
    patient_id: uuid.UUID
    provider_display_name: str
    starts_at: dt.datetime  # timezone-aware, from clinic.slots.starts_at
    status: str


class SystemDataReader(Protocol):
    """Reads system data by id. Implementations: services.safety.pg.PgSystemData (production)
    and InMemorySystemData (tests and the eval harness only)."""

    def appointment(self, appointment_id: uuid.UUID) -> AppointmentRow | None: ...

    def slot_start(self, slot_id: uuid.UUID) -> dt.datetime | None: ...

    def slot_provider(self, slot_id: uuid.UUID) -> str | None: ...

    def provider_name(self, provider_id: uuid.UUID) -> str | None: ...


_READERS: set[type] = set()


def register_reader(cls: type) -> type:
    """Class decorator: only registered reader classes may feed DB-lookup mint functions."""
    _READERS.add(cls)
    return cls


@register_reader
class InMemorySystemData:
    """Test/eval stand-in for the database. Refused in the production profile."""

    def __init__(self, appointments: list[AppointmentRow] | None = None) -> None:
        if os.environ.get("CLINIC_DEPLOY_PROFILE", "dev").strip().lower() == "production":
            raise ProvenanceError("slot.in_memory_reader_in_production")
        self._appointments = {a.appointment_id: a for a in appointments or []}
        self.slot_starts: dict[uuid.UUID, dt.datetime] = {}
        self.slot_providers: dict[uuid.UUID, str] = {}

    def appointment(self, appointment_id: uuid.UUID) -> AppointmentRow | None:
        return self._appointments.get(appointment_id)

    def slot_start(self, slot_id: uuid.UUID) -> dt.datetime | None:
        return self.slot_starts.get(slot_id)

    def slot_provider(self, slot_id: uuid.UUID) -> str | None:
        return self.slot_providers.get(slot_id)

    def provider_name(self, provider_id: uuid.UUID) -> str | None:
        return getattr(self, "provider_names", {}).get(provider_id)


CLINIC_TZ = dt.timezone(dt.timedelta(hours=5))  # Pakistan Standard Time, no DST


def appointment_slots(
    reader: SystemDataReader, appointment_id: uuid.UUID, patient_id: uuid.UUID
) -> dict[str, SystemSlot]:
    """`provider`, `appt_date`, `appt_time` of one booked appointment of THIS patient, read from
    the database by id. Raises ProvenanceError if not found, not booked or another patient's."""
    if type(reader) not in _READERS:
        raise ProvenanceError("slot.reader_not_registered")
    if not isinstance(appointment_id, uuid.UUID):
        raise ProvenanceError("slot.lookup_key")
    row = reader.appointment(appointment_id)
    if row is None or row.status != "booked":
        raise ProvenanceError("slot.lookup_not_found")
    if row.patient_id != patient_id:
        raise ProvenanceError("slot.lookup_other_patient")
    if type(row.provider_display_name) is not str or not isinstance(row.starts_at, dt.datetime):
        raise ProvenanceError("slot.lookup_bad_row")
    local = row.starts_at.astimezone(CLINIC_TZ)
    src = f"db:appointments:{appointment_id}"
    return {
        "provider": _mint("provider_name", row.provider_display_name, src),
        "appt_date": _mint("date", local.date(), src),
        "appt_time": _mint("time", local.time().replace(second=0, microsecond=0), src),
    }


def slot_time_slots(reader: SystemDataReader, slot_id: uuid.UUID) -> dict[str, SystemSlot]:
    """`appt_date`, `appt_time` of one schedule slot, read from the database by id (ADR 0021:
    SMS booking/cancellation/waitlist-offer templates carry date, time and clinic only). The
    caller never supplies a value. Raises ProvenanceError if not found."""
    if type(reader) not in _READERS:
        raise ProvenanceError("slot.reader_not_registered")
    if not isinstance(slot_id, uuid.UUID):
        raise ProvenanceError("slot.lookup_key")
    starts_at = reader.slot_start(slot_id)
    if not isinstance(starts_at, dt.datetime) or starts_at.tzinfo is None:
        raise ProvenanceError("slot.lookup_not_found")
    local = starts_at.astimezone(CLINIC_TZ)
    src = f"db:slots:{slot_id}"
    return {
        "appt_date": _mint("date", local.date(), src),
        "appt_time": _mint("time", local.time().replace(second=0, microsecond=0), src),
    }


def slot_offer_slots(reader: SystemDataReader, slot_id: uuid.UUID) -> dict[str, SystemSlot]:
    """`provider`, `appt_date`, `appt_time` of one schedule slot, read from the database by id
    (voice booking: several free times read out with their doctor, and the confirmation before
    booking; ADR 0032). The caller never supplies a value. Raises ProvenanceError if not found."""
    out = slot_time_slots(reader, slot_id)
    name = reader.slot_provider(slot_id)
    if type(name) is not str or not name:
        raise ProvenanceError("slot.lookup_not_found")
    out["provider"] = _mint("provider_name", name, f"db:slots:{slot_id}")
    return out


def provider_slots(reader: SystemDataReader, provider_id: uuid.UUID) -> dict[str, SystemSlot]:
    """`provider`: an ACTIVE clinic doctor's display name, read from the provider list by id
    ("Did you mean Dr X?", ADR 0040). The caller never supplies the value: the id comes from the
    phonetic match / the model's choice among the listed ids. Raises ProvenanceError if not
    found or inactive."""
    if type(reader) not in _READERS:
        raise ProvenanceError("slot.reader_not_registered")
    if not isinstance(provider_id, uuid.UUID):
        raise ProvenanceError("slot.lookup_key")
    name = reader.provider_name(provider_id)
    if type(name) is not str or not name:
        raise ProvenanceError("slot.lookup_not_found")
    return {"provider": _mint("provider_name", name, f"db:providers:{provider_id}")}


# -- validated parsers ----------------------------------------------------------------------------
def _raw(text: PatientText | str) -> str:
    if isinstance(text, PatientText):
        return text.raw
    if type(text) is str:
        return text
    raise ProvenanceError("parse.not_text")


def parse_date(text: PatientText | str, *, today: dt.date, max_days_ahead: int = 365) -> SystemSlot:
    """YYYY-MM-DD, DD-MM-YYYY or DD/MM/YYYY (Urdu digits folded), within [today, today + max].
    Only a `datetime.date` leaves this function: none of the input text does."""
    s = fold(_raw(text)).strip()
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", s)
        if not m:
            raise ProvenanceError("parse.date_format")
        d, mo, y = map(int, m.groups())
    try:
        value = dt.date(y, mo, d)
    except ValueError:
        raise ProvenanceError("parse.date_invalid") from None
    if not (today <= value <= today + dt.timedelta(days=max_days_ahead)):
        raise ProvenanceError("parse.date_out_of_range")
    return _mint("date", value, "validated:date_parser")


def parse_time(text: PatientText | str) -> SystemSlot:
    """HH:MM (24 h) or H[:MM] am/pm. Only a `datetime.time` leaves this function."""
    s = fold(_raw(text)).strip()
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", s)
    if not m:
        raise ProvenanceError("parse.time_format")
    h, mi, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ampm:
        if not 1 <= h <= 12:
            raise ProvenanceError("parse.time_invalid")
        h = h % 12 + (12 if ampm == "pm" else 0)
    elif m.group(2) is None:
        raise ProvenanceError("parse.time_format")  # a bare number is ambiguous
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        raise ProvenanceError("parse.time_invalid")
    return _mint("time", dt.time(h, mi), "validated:time_parser")


# -- generator ------------------------------------------------------------------------------------
def new_otp() -> tuple[SystemSlot, str]:
    """A fresh 6-digit one-time code: the slot for the SMS template, and the code to hash."""
    code = f"{secrets.randbelow(10**6):06d}"
    return _mint("otp_code", code, "generated:otp"), code
