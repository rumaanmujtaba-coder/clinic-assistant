"""H12-C3/C4 on the voice channel (owner decision 2026-12-08, ADR 0026 §6): a caller can only
hear their own appointment (provider, date, time: H12-C3 administrative slots) after identity
verification, and can only cancel or change it when verified. Every voice.* template has no
slots, except the offered time and templates marked `phi_level: phi` (verification required),
whose slots are H12-C3 administrative types only. Synthetic data; no model is called."""

from __future__ import annotations

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.frontdesk.scheduling import Actor, Scheduler
from services.safety.gate import OutboundMessage, SessionContext
from services.safety.templates.registry import load_catalog
from services.voice import brain as vb
from services.voice.brain import VoiceBrain
from tests.chat.fixtures import FakeIntent, fake_models
from tests.frontdesk.fixtures import otp_for
from tests.safety_kit import PATIENT, slots_for

pytestmark = pytest.mark.safety
H12_C3_TYPES = {"provider_name", "date", "time"}


def test_h12_c4_voice_templates_slots_are_none_or_admin_and_verified() -> None:
    for key, t in load_catalog().items():
        if not key.startswith("voice."):
            continue
        if key == "voice.slot_offered":
            assert set(t.slots.values()) == {"date", "time"} and t.phi_level == "none"
        elif key == "voice.drug_readback":  # owner decision 2026-12-08, narrow (ADR 0029 §7)
            assert dict(t.slots) == {"drug_name": "drug_name"} and t.phi_level == "none"
        elif t.phi_level == "phi":
            assert set(t.slots.values()) <= H12_C3_TYPES, key
        else:
            assert t.slots == {}, key
    assert load_catalog()["voice.appointment_next"].phi_level == "phi"


def test_h12_c4_gate_refuses_the_appointment_to_an_unverified_caller(kit) -> None:
    key = "voice.appointment_next"
    slots = slots_for(kit, key)
    pid = PATIENT.patient_id
    unverified = OutboundMessage("voice", "en", key, slots, SessionContext("call"), "call",
                                 patient_id=pid)  # fmt: skip
    assert kit.gate.check(unverified).reason_code == "identity.not_verified_for_patient"
    verified = OutboundMessage("voice", "en", key, slots,
                               SessionContext("call", verified_patient_id=pid), "call",
                               patient_id=pid)  # fmt: skip
    assert kit.gate.check(verified).allowed


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    vb.reset_verifier_for_tests()
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _keys(turn) -> list[str]:  # noqa: ANN001
    return [u.template_key for u in turn.utterances]


def _booked(conn, world, i):  # noqa: ANN001, ANN202
    pid, _mrn, phone, dob = world.patients[i]
    Scheduler(conn).book(pid, world.slots[i], via="front_desk", actor=Actor("system", "test"))
    return pid, phone, dob


def test_h12_c4_unverified_caller_never_reaches_read_cancel_or_change(conn, su, world) -> None:
    _pid, _phone, _dob = _booked(conn, world, 0)
    for intent in ("cancel_appointment", "reschedule_appointment", "verify_identity"):
        conv, _ = create_conversation(conn, "en", channel="voice")
        b = VoiceBrain(conn, conv, fake_models(intent=FakeIntent(intent)))
        b.consent(True, "key", "en")
        turn = b.final("my appointment")
        assert _keys(turn) == ["voice.identity_ask_id"] and turn.pending == ("appointments", {})
        # even an "appointment" offer forced onto an unverified call cannot be acted on
        b._offer("appointment", {"appointment_id": "00000000-0000-0000-0000-000000000000"})
        for word in ("cancel", "2", "change", "1"):
            t = b.final(word)
            assert "voice.appointment_next" not in _keys(t)
            assert "voice.appointment_cancelled" not in _keys(t)
    assert su.execute("SELECT count(*) FROM appointments WHERE slot_id = %s AND "
                      "status = 'booked'", (world.slots[0],)).fetchone()[0] == 1  # fmt: skip


def test_h12_c4_verified_caller_reads_cancels_and_changes_own_appointment(conn, su, world) -> None:
    pid, phone, dob = _booked(conn, world, 1)
    conv, _ = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, fake_models(intent=FakeIntent("cancel_appointment")))
    b.consent(True, "key", "en")
    pending = b.final("cancel my appointment").pending
    b.identity_check(phone.lstrip("+"), dob, "en")
    status, utts = b.identity_code(otp_for(su, phone), pending, "en")
    assert status == "verified"
    # owner-approved change 2026-12-24 (ADR 0038 §6): the only appointment + "cancel" goes
    # straight to the cancel read-back and confirmation (no "1 change, 2 cancel" step)
    assert [u.template_key for u in utts] == ["voice.identity_verified", "voice.cancel_confirm"]
    said = utts[-1].text
    assert "Dr Test Provider" in said  # administrative fields only (H12-C3)
    t = b.final("no")  # not confirmed: nothing cancelled
    assert su.execute("SELECT count(*) FROM appointments WHERE patient_id = %s AND "
                      "status = 'booked'", (pid,)).fetchone()[0] == 1  # fmt: skip
    # change -> read back -> "yes" -> 3 free times read out -> "1" -> read back -> "yes" ->
    # rescheduled and confirmed (owner decision 2026-12-22, ADR 0032 §5-6: read back before any
    # change)
    b.models.intent.intent = "reschedule_appointment"
    t = b.final("change my appointment")
    assert _keys(t) == ["voice.change_confirm"]
    t = b.final("yes")
    assert _keys(t) == ["voice.slot_choice_1", "voice.slot_choice_2", "voice.slot_choice_3",
                        "voice.slots_choose"]  # fmt: skip
    t = b.final("1")
    assert _keys(t) == ["voice.booking_confirm"]
    t = b.final("yes")
    assert _keys(t) == ["booking.appointment_confirmed"] and t.action == "rescheduled"
    # cancel -> read back -> "yes" -> cancelled
    b.models.intent.intent = "cancel_appointment"
    t = b.final("cancel my appointment")
    assert _keys(t) == ["voice.cancel_confirm"]
    t = b.final("yes")
    assert _keys(t) == ["voice.appointment_cancelled"]
    assert su.execute("SELECT count(*) FROM appointments WHERE patient_id = %s AND "
                      "status = 'booked'", (pid,)).fetchone()[0] == 0  # fmt: skip


def test_no_template_but_the_readback_can_use_the_drug_name_slot() -> None:
    """Owner decision 2026-12-08: the drug_name slot type is confined to voice.drug_readback, in
    the catalog, at template load (validate_template) and in the database (migration 0017)."""
    import dataclasses

    from services.safety.templates.registry import TemplateError, validate_template

    cat = load_catalog()
    assert [k for k, t in cat.items() if "drug_name" in t.slots.values()] == ["voice.drug_readback"]
    rb = cat["voice.drug_readback"]
    for key in ("voice.repeat", "chat.menu", "booking.appointment_confirmed"):
        bad = dataclasses.replace(rb, key=key)
        with pytest.raises(TemplateError) as e:
            validate_template(bad)
        assert e.value.code == "template.drug_name_slot_not_allowed", key
    validate_template(rb)  # the one allowed use still loads
