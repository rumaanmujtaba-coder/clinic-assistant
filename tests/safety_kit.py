"""In-memory safety-core kit: seed-approved catalog, gate, sender, escalation, identity."""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field

import pytest

from services.safety.config import SafetyConfig, load_config
from services.safety.escalation import EscalationService, TurnContext
from services.safety.gate import OutboundGate, OutboundSender, SessionContext
from services.safety.identity import IdentityVerifier, InMemoryDirectory, PatientIdentity
from services.safety.ports import (
    InMemoryAlertSink,
    InMemoryAuditSink,
    InMemoryEscalationStore,
    InMemoryTransport,
)
from services.safety.templates.registry import TemplateRegistry

PATIENT = PatientIdentity(
    uuid.UUID("00000000-0000-4000-8000-000000000001"),
    "SYN-000101",
    dt.date(1985, 3, 14),
    "+920000000101",
    "ur",
)
OTHER = PatientIdentity(
    uuid.UUID("00000000-0000-4000-8000-000000000002"),
    "SYN-000102",
    dt.date(1990, 7, 1),
    "+920000000102",
    "en",
)


class Clock:
    def __init__(self) -> None:
        self.now = dt.datetime(2026, 12, 2, 9, 0, tzinfo=dt.UTC)

    def __call__(self) -> dt.datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now += dt.timedelta(**kw)


@dataclass
class Kit:
    config: SafetyConfig
    registry: TemplateRegistry
    audit: InMemoryAuditSink
    alerts: InMemoryAlertSink
    store: InMemoryEscalationStore
    transports: dict[str, InMemoryTransport]
    gate: OutboundGate
    sender: OutboundSender
    escalation: EscalationService
    identity: IdentityVerifier
    clock: Clock
    directory: InMemoryDirectory = field(default=None)  # type: ignore[assignment]

    def sent(self, channel: str) -> list[str]:
        return [text for _, _, text in self.transports[channel].sent]

    def all_sent(self) -> list[str]:
        return [t for tr in self.transports.values() for _, _, t in tr.sent]

    def turn(self, channel: str = "chat", language: str = "en", **kw: object) -> TurnContext:
        ref = f"sess-{uuid.uuid4().hex[:12]}"
        return TurnContext(SessionContext(ref), channel, language, ref, **kw)  # type: ignore[arg-type]


@pytest.fixture
def kit() -> Kit:
    config = load_config()
    registry = TemplateRegistry(guard_models=frozenset({"Qwen3Guard-Gen-4B"}))
    registry.seed_approve_all()
    audit, alerts, store = InMemoryAuditSink(), InMemoryAlertSink(), InMemoryEscalationStore()
    transports = {c: InMemoryTransport(c) for c in ("chat", "web", "sms", "voice")}
    gate = OutboundGate(registry, config, audit, alerts)
    sender = OutboundSender(gate, transports)
    clock = Clock()
    directory = InMemoryDirectory([PATIENT, OTHER])
    return Kit(
        config,
        registry,
        audit,
        alerts,
        store,
        transports,
        gate,
        sender,
        EscalationService(store, alerts, sender, config, audit),
        IdentityVerifier(directory, sender, audit, alerts, config, clock=clock),
        clock,
        directory,
    )


def slots_for(kit: Kit, key: str, patient_id: uuid.UUID = PATIENT.patient_id) -> dict:
    """Valid system-provenance slots for every catalog template (minted, never hand-made)."""
    from services.safety.provenance import (
        AppointmentRow,
        InMemorySystemData,
        appointment_slots,
        config_slot,
        emergency_slots,
        new_otp,
    )

    row = AppointmentRow(
        uuid.uuid4(),
        patient_id,
        "Dr Sana Malik",
        dt.datetime(2026, 12, 9, 5, 30, tzinfo=dt.UTC),
        "booked",
    )
    appt = appointment_slots(InMemorySystemData([row]), row.appointment_id, patient_id)
    phone = {"clinic_phone": config_slot(kit.config, "clinic_phone")}
    builders = {
        "safety.emergency_advice": lambda: emergency_slots(kit.config),
        "safety.urgent_review_notice": lambda: phone,
        "safety.handoff_offer": lambda: {},
        "safety.inbound_refusal": lambda: {},
        "safety.ai_unavailable_handoff": lambda: emergency_slots(kit.config),
        "identity.otp_code": lambda: {
            "otp_code": new_otp()[0],
            "clinic_name": config_slot(kit.config, "clinic_name"),
        },
        "identity.locked": lambda: phone,
        "booking.appointment_confirmed": lambda: appt,
        "booking.reminder_sms": lambda: {
            "clinic_name": config_slot(kit.config, "clinic_name"),
            "appt_date": appt["appt_date"],
            "appt_time": appt["appt_time"],
        },
    }
    # Phase 6 part 2a SMS templates (ADR 0021): the same clinic/date/time slots as the reminder.
    for k in (
        "booking.confirmed_sms",
        "booking.rescheduled_sms",
        "booking.cancelled_sms",
        "waitlist.offer_sms",
    ):
        builders[k] = builders["booking.reminder_sms"]
    # Owner items 2026-12-22: waitlist removal SMS (clinic name only); staff quick replies (none).
    builders["waitlist.removed_sms"] = lambda: {
        "clinic_name": config_slot(kit.config, "clinic_name")
    }
    builders["staff.quick.call_shortly"] = builders["staff.quick.please_hold"] = lambda: {}
    # ADR 0034 (after-visit summary): the ready SMS carries the clinic name only; the safety-net
    # line has no slots.
    builders["avs.ready_sms"] = builders["waitlist.removed_sms"]
    builders["avs.safety_net"] = lambda: {}
    if key == "chat.staff_will_reply":  # owner 2026-12-22 (ADR 0031 §3): emergency numbers
        return emergency_slots(kit.config)
    # Phase 6 part 2b chat and FAQ templates (ADR 0023), Phase 8 intake (ADR 0024): no slots.
    if key.startswith(("chat.", "faq.", "intake.")):
        return {}
    # Phase 7 part 2 voice templates (ADR 0026): no slots, except the offered time ...
    if key == "voice.slot_offered":
        return {"appt_date": appt["appt_date"], "appt_time": appt["appt_time"]}
    # ... the drug-name read-back (owner decision 2026-12-08, narrow, ADR 0029 §7): ONLY this
    # template and ONLY its formulary drug_name slot, minted by the formulary lookup.
    if key == "voice.drug_readback":
        from services.safety.provenance import formulary_drug_slot

        t = kit.registry.templates[key]
        assert dict(t.slots) == {"drug_name": "drug_name"}, t.slots
        return {"drug_name": formulary_drug_slot("F011", "Augmentin")}
    # ... and (owner decision 2026-12-08, narrow) templates explicitly marked as requiring
    # identity verification (`phi_level: phi`, which the gate refuses without a verified
    # session), whose slots are ONLY the H12-C3 administrative types. Every other voice.*
    # template keeps the no-slots assumption.
    if key.startswith("voice."):
        t = kit.registry.templates[key]
        if t.phi_level != "phi":
            return {}
        by_type = {"provider_name": appt["provider"], "date": appt["appt_date"],
                   "time": appt["appt_time"]}  # fmt: skip
        assert set(t.slots.values()) <= set(by_type), (key, t.slots)  # H12-C3 types only
        return {name: by_type[typ] for name, typ in t.slots.items()}
    return builders[key]()
