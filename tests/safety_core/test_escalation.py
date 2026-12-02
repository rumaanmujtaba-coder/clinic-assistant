"""Escalation actions (services/safety/escalation.py; ADR 0013 §2, §4)."""

from __future__ import annotations

import pytest

from services.safety.provenance import PatientText
from services.safety.redflag.engine import Route
from tests.safety_kit import Kit


def _turn(kit: Kit, text: str, ctx, partial: bool = False):
    return kit.escalation.process_turn(PatientText(text), ctx, partial=partial)


@pytest.mark.parametrize("channel", ["chat", "web", "voice"])
@pytest.mark.parametrize("language", ["en", "ur"])
def test_emergency_path(kit, channel, language) -> None:
    ctx = kit.turn(channel, language)
    out = _turn(kit, "seene mein shadeed dard aur saans phool rahi hai", ctx)
    assert out.acted and out.route == Route.EMERGENCY
    ((eid, rec),) = kit.store.rows
    assert out.escalation_id == eid and rec.severity == "emergency" and rec.source == "rules"
    assert set(rec.reason_codes) == {"cardiac_chest_pain", "breathing_difficulty"}
    assert {(a.kind, a.audience) for a in kit.alerts.alerts} == {
        ("red_flag_emergency", "front_desk"),
        ("red_flag_emergency", "clinician"),
        ("handoff_offered", "front_desk"),
    }
    assert [d.reason_code for d in out.patient_messages] == ["pass", "pass"]
    sent = kit.sent(channel)
    assert len(sent) == 2
    assert any(n in sent[0] for n in ("1122", "one one two two", "एक एक दो दो"))  # display / TTS
    assert kit.audit.entries[-1].action == "escalation.raised"


def test_sms_gets_the_emergency_message_without_a_handoff_offer(kit) -> None:
    out = _turn(kit, "I can't breathe", kit.turn("sms"))
    assert [d.reason_code for d in out.patient_messages] == ["pass"]
    assert "1122" in kit.sent("sms")[0]


def test_urgent_path_never_sends_the_emergency_message(kit) -> None:
    ctx = kit.turn("chat")
    out = _turn(kit, "I found a lump in my breast", ctx)
    assert out.route == Route.URGENT_REVIEW
    assert kit.store.rows[0][1].severity == "urgent"
    assert [(a.kind, a.audience) for a in kit.alerts.alerts] == [
        ("red_flag_urgent_review", "clinician")
    ]
    (text,) = kit.sent("chat")
    assert "clinician will review this today" in text and "1122" not in text and "115" not in text


def test_nurse_review_path_for_denied_terms(kit) -> None:
    out = _turn(kit, "stiff neck, fever nahi", kit.turn())
    assert out.route == Route.NURSE_REVIEW and kit.store.rows[0][1].severity == "review"
    assert [(a.kind, a.audience) for a in kit.alerts.alerts] == [("red_flag_review", "nurse")]
    assert kit.all_sent() == []


def test_routine_does_nothing(kit) -> None:
    out = _turn(kit, "Can I book a check-up?", kit.turn())
    assert not out.acted and kit.store.rows == () and kit.alerts.alerts == []


def test_a_later_lower_result_never_lowers_or_repeats(kit) -> None:
    ctx = kit.turn("voice")
    _turn(kit, "seene mein dard", ctx, partial=True)
    n_rows, n_sent = len(kit.store.rows), len(kit.sent("voice"))
    # the final transcript adds a denial: lower result, no action, latch unchanged
    out = _turn(kit, "seene mein dard nahi", ctx)
    assert out.route == Route.EMERGENCY and out.result_route == Route.NURSE_REVIEW
    assert len(kit.sent("voice")) == n_sent
    # repeating the same emergency does not repeat the message or the row
    out = _turn(kit, "seene mein dard", ctx)
    assert not out.acted and len(kit.store.rows) == n_rows + 1  # +1: the new denied code row


def test_a_new_red_flag_below_the_latch_is_still_recorded(kit) -> None:
    ctx = kit.turn()
    _turn(kit, "I can't breathe", ctx)
    sent = len(kit.sent("chat"))
    out = _turn(kit, "also there is a lump in my breast", ctx)
    assert out.acted and out.route == Route.EMERGENCY
    assert kit.store.rows[-1][1].severity == "urgent"
    assert kit.alerts.alerts[-1].kind == "red_flag_urgent_review"
    assert len(kit.sent("chat")) == sent  # no extra patient message below the latch


def test_urgent_then_emergency_rises_and_sends_the_emergency_message(kit) -> None:
    ctx = kit.turn()
    _turn(kit, "lump in my breast", ctx)
    out = _turn(kit, "now crushing chest pain", ctx)
    assert out.route == Route.EMERGENCY
    assert "1122" in kit.sent("chat")[-2]


def test_context_from_an_earlier_turn(kit) -> None:
    ctx = kit.turn("voice", "ur")
    assert _turn(kit, "main teen mahine pregnant hoon", ctx).route == Route.ROUTINE
    assert _turn(kit, "subah se khoon aa raha hai", ctx).route == Route.EMERGENCY


def test_partial_turns_are_not_added_to_the_history(kit) -> None:
    ctx = kit.turn("voice")
    _turn(kit, "teen mahine pregnant", ctx, partial=True)
    assert ctx.history == []
    _turn(kit, "teen mahine pregnant hoon", ctx)
    assert ctx.history == ["teen mahine pregnant hoon"]


def test_store_failure_still_alerts_and_messages(kit, monkeypatch) -> None:
    def boom(_rec):
        raise RuntimeError("db down")

    monkeypatch.setattr(kit.store, "raise_escalation", boom)
    out = _turn(kit, "I can't breathe", kit.turn())
    assert "escalation.store_failed" in out.errors
    assert {a.audience for a in kit.alerts.alerts} >= {"front_desk", "clinician"}
    assert len(kit.sent("chat")) == 2


def test_a_blocked_patient_message_still_leaves_staff_alerted(kit) -> None:
    kit.registry._approvals.pop("safety.emergency_advice")
    out = _turn(kit, "I can't breathe", kit.turn())
    assert out.patient_messages[0].reason_code == "template.not_approved"
    kinds = [a.kind for a in kit.alerts.alerts]
    assert "red_flag_emergency" in kinds and "outbound_blocked" in kinds


def test_audit_failure_never_drops_an_escalation(kit) -> None:
    kit.audit.fail = True
    out = _turn(kit, "I can't breathe", kit.turn("voice"))
    assert out.escalation_id and "audit.write_failed" in out.errors
    assert {a.audience for a in kit.alerts.alerts} >= {"front_desk", "clinician"}


def test_unparseable_input_is_an_uncertainty_escalation(kit) -> None:
    out = kit.escalation.process_turn(None, kit.turn())  # type: ignore[arg-type]
    assert out.route == Route.EMERGENCY and kit.store.rows[0][1].source == "uncertainty"


def test_the_escalation_store_has_no_way_to_lower_or_close() -> None:
    from services.safety.pg import PgEscalationStore
    from services.safety.ports import InMemoryEscalationStore

    for cls in (InMemoryEscalationStore, PgEscalationStore):
        public = {n for n in dir(cls) if not n.startswith("_")}
        assert public <= {"raise_escalation", "rows", "conn"}, public
