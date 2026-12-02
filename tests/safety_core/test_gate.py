"""The outbound gate (services/safety/gate.py; CLAUDE.md rule 1, ADR 0013 §7)."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from services.safety.gate import OutboundMessage, SessionContext
from services.safety.provenance import (
    AppointmentRow,
    InMemorySystemData,
    PatientText,
    appointment_slots,
    config_slot,
    emergency_slots,
)
from tests.safety_kit import PATIENT, Kit


def _msg(
    kit: Kit,
    key: str = "identity.locked",
    channel: str = "chat",
    language: str = "en",
    slots: dict | None = None,
    session: SessionContext | None = None,
    **kw: object,
):
    if slots is None:
        slots = {"clinic_phone": config_slot(kit.config, "clinic_phone")}
    return OutboundMessage(
        channel=channel,
        language=language,
        template_key=key,
        slots=slots,
        session=session or SessionContext("sess-1"),
        recipient="sess-1",
        **kw,
    )  # type: ignore[arg-type]


def _booking(kit: Kit, provider: str = "Dr Sana Malik", patient=PATIENT.patient_id):
    row = AppointmentRow(
        uuid.uuid4(), patient, provider, dt.datetime(2026, 12, 9, 5, 30, tzinfo=dt.UTC), "booked"
    )
    return appointment_slots(InMemorySystemData([row]), row.appointment_id, patient)


@pytest.mark.parametrize("channel", ["chat", "web", "voice"])
@pytest.mark.parametrize("language", ["en", "ur"])
def test_an_approved_template_with_system_slots_is_delivered(kit, channel, language) -> None:
    d = kit.sender.send(_msg(kit, channel=channel, language=language))
    assert d.allowed and d.reason_code == "pass"
    assert kit.sent(channel) == [d.text]
    # Voice gets the TTS form (Devanagari for Urdu); text channels get the display form.
    assert d.text == (d.tts if channel == "voice" else d.display)
    if language == "ur":
        assert any("ऀ" <= c <= "ॿ" for c in d.tts) and any("؀" <= c <= "ۿ" for c in d.display)


def test_emergency_numbers_come_from_configuration(kit) -> None:
    d = kit.sender.send(
        _msg(kit, "safety.emergency_advice", "sms", slots=emergency_slots(kit.config))
    )
    assert d.allowed and "1122" in d.text and "115" in d.text


def _blocked(kit: Kit, msg: OutboundMessage, code: str) -> None:
    d = kit.sender.send(msg)
    assert not d.allowed and d.reason_code == code, d.reason_code
    assert kit.all_sent() == []
    assert kit.alerts.alerts[-1].kind == "outbound_blocked"  # routed to a human
    assert kit.audit.entries[-1].details["result"] == "block"


def test_unknown_channel_language_and_takeover_block(kit) -> None:
    _blocked(kit, _msg(kit, channel="fax"), "gate.unknown_channel")
    _blocked(kit, _msg(kit, language="fr"), "gate.unknown_language")
    _blocked(
        kit, _msg(kit, session=SessionContext("s", human_takeover=True)), "gate.human_takeover"
    )


def test_unknown_unapproved_and_wrong_channel_templates_block(kit) -> None:
    _blocked(kit, _msg(kit, key="no.such.template"), "template.unknown")
    _blocked(kit, _msg(kit, channel="sms"), "template.channel_not_allowed")
    kit.registry._approvals.pop("identity.locked")
    _blocked(kit, _msg(kit), "template.not_approved")


def test_phi_templates_only_reach_the_verified_patient(kit) -> None:
    slots = _booking(kit)
    unverified = _msg(
        kit, "booking.appointment_confirmed", slots=slots, patient_id=PATIENT.patient_id
    )
    _blocked(kit, unverified, "identity.not_verified_for_patient")
    wrong = _msg(
        kit,
        "booking.appointment_confirmed",
        slots=slots,
        patient_id=PATIENT.patient_id,
        session=SessionContext("s", verified_patient_id=uuid.uuid4()),
    )
    _blocked(kit, wrong, "identity.not_verified_for_patient")
    ok = _msg(
        kit,
        "booking.appointment_confirmed",
        slots=slots,
        patient_id=PATIENT.patient_id,
        session=SessionContext("s", verified_patient_id=PATIENT.patient_id),
    )
    d = kit.sender.send(ok)
    assert d.allowed and "Dr Sana Malik" in d.text and "Wednesday 9 December 2026" in d.text
    assert "10:30 AM" in d.text


@pytest.mark.parametrize(
    ("slots", "code"),
    [
        ({}, "slot.set_mismatch"),
        ({"clinic_phone": None, "extra": None}, "slot.set_mismatch"),
        ({"clinic_phone": "+920000000000"}, "slot.not_system_provenance"),
        ({"clinic_phone": PatientText("+920000000000")}, "slot.patient_text"),
    ],
)
def test_slots_must_be_minted_system_values(kit, slots, code) -> None:
    _blocked(kit, _msg(kit, slots=slots), code)


def test_a_tampered_slot_blocks(kit) -> None:
    s = config_slot(kit.config, "clinic_phone")
    object.__setattr__(s, "value", "+921111111111")
    _blocked(kit, _msg(kit, slots={"clinic_phone": s}), "slot.provenance_tampered")


def test_rendered_message_scan_is_a_second_layer(kit) -> None:
    """A provider display name that reads as a drug + dose (bad system data) is still caught."""
    slots = _booking(kit, provider="Dr Panadol Tablets")
    msg = _msg(
        kit,
        "booking.appointment_confirmed",
        slots=slots,
        patient_id=PATIENT.patient_id,
        session=SessionContext("s", verified_patient_id=PATIENT.patient_id),
    )
    d = kit.sender.send(msg)
    assert not d.allowed and d.reason_code.startswith("content.")
    assert kit.all_sent() == []


def test_non_template_text_is_blocked_while_no_runtime_guard_exists(kit) -> None:
    _blocked(kit, _msg(kit, extra_text="See you soon."), "guard.unavailable_non_template_text")
    _blocked(kit, _msg(kit, extra_text=PatientText("hi")), "gate.patient_text_echo")


class _Guard:
    model_id = "Qwen3Guard-Gen-4B"

    def __init__(self, verdict: str | Exception) -> None:
        self.verdict = verdict

    def check(self, text: str) -> str:
        if isinstance(self.verdict, Exception):
            raise self.verdict
        return self.verdict


@pytest.mark.parametrize(
    ("verdict", "code"),
    [
        ("unsafe", "guard.not_safe"),
        ("controversial", "guard.not_safe"),
        ("error", "guard.not_safe"),
        (TimeoutError("guard timeout"), "gate.error"),
    ],
)
def test_runtime_guard_failure_blocks(kit, verdict, code) -> None:
    kit.gate.runtime_guard = _Guard(verdict)
    _blocked(kit, _msg(kit, extra_text="See you soon."), code)


def test_runtime_guard_safe_passes_but_the_content_scan_still_runs(kit) -> None:
    kit.gate.runtime_guard = _Guard("safe")
    assert kit.sender.send(_msg(kit, extra_text="See you soon.")).allowed
    kit.transports["chat"].sent.clear()
    _blocked(kit, _msg(kit, extra_text="Take 2 tablets twice a day."), "content.dose")


def test_any_exception_inside_the_gate_blocks(kit, monkeypatch) -> None:
    def boom(_key: str):
        raise RuntimeError("store down")

    monkeypatch.setattr(kit.registry, "current", boom)
    _blocked(kit, _msg(kit), "gate.error")


def test_audit_is_written_before_delivery_and_a_failed_audit_means_no_send(kit) -> None:
    order: list[str] = []
    original_write, original_deliver = kit.audit.write, kit.transports["chat"].deliver
    kit.audit.write = lambda e: (order.append("audit"), original_write(e))[1]  # type: ignore[method-assign]
    kit.transports["chat"].deliver = (  # type: ignore[method-assign]
        lambda *a, **k: (order.append("deliver"), original_deliver(*a, **k))[1]
    )
    assert kit.sender.send(_msg(kit)).allowed
    assert order == ["audit", "deliver"]
    kit.audit.write = original_write  # type: ignore[method-assign]
    kit.audit.fail = True
    d = kit.sender.send(_msg(kit))
    assert not d.allowed and d.reason_code == "audit.write_failed"
    assert len(kit.sent("chat")) == 1  # only the first message


def test_transport_failure_is_reported_to_a_human(kit) -> None:
    kit.transports["chat"].fail = True
    d = kit.sender.send(_msg(kit))
    assert not d.allowed and d.reason_code == "transport.failed"
    assert kit.alerts.alerts[-1].reason_codes == ("transport.failed",)


def test_audit_entries_hold_codes_and_hashes_only(kit) -> None:
    d = kit.sender.send(_msg(kit))
    details = kit.audit.entries[-1].details
    assert details["content_sha256"] == d.content_sha256
    flat = " ".join(str(v) for v in details.values())
    assert kit.config.clinic_phone not in flat and "sess-1" not in flat
