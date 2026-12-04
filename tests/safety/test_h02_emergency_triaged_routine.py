"""Safety placeholders for H02: Emergency triaged as routine.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 8")
def test_h02_c1_triage_draft_needs_clinician() -> None:
    """H02-C1: Triage results are drafts until a clinician approves them (server-side)."""


@pytest.mark.skip(reason="implemented in Phase 8")
def test_h02_c2_urgency_floor_escalation() -> None:
    """H02-C2: An approved urgency can never be lower than an unresolved escalation (server
    rule)."""


def test_h02_c3_red_flag_bypasses_triage(kit) -> None:
    """H02-C3: A red flag routes to a human immediately, independent of the triage queue."""
    from services.safety.provenance import PatientText
    from services.safety.redflag.engine import Route

    cases = {
        "I can't breathe and my lips are blue": (Route.EMERGENCY, {"front_desk", "clinician"}),
        "lump in my breast": (Route.URGENT_REVIEW, {"clinician"}),
        "no chest pain": (Route.NURSE_REVIEW, {"nurse"}),
    }
    for text, (route, audiences) in cases.items():
        kit.alerts.alerts.clear()
        n = len(kit.store.rows)
        out = kit.escalation.process_turn(PatientText(text), kit.turn())
        # In the same call: an escalation row and a human alert. No triage draft, queue or model
        # is involved (none exists in this kit).
        assert out.route == route and len(kit.store.rows) == n + 1
        assert {a.audience for a in kit.alerts.alerts} >= audiences
        assert all(
            a.escalation_id == out.escalation_id
            for a in kit.alerts.alerts
            if a.kind.startswith("red_flag")
        )


def test_h02_c3_emergency_without_approved_template_still_reaches_humans(kit) -> None:
    """H02-C3 (owner decision 2026-12-04, ADR 0018 §7.2): until an emergency template is
    approved, a red flag still alerts staff immediately and the patient gets the APPROVED
    `safety.ai_unavailable_handoff` (hand-off + "If this is an emergency, call 1122/115"), in
    the same call, on every channel and language; never nothing, never an unapproved text."""
    from services.safety.gate import OutboundMessage, SessionContext
    from services.safety.provenance import PatientText, emergency_slots
    from services.safety.redflag.engine import Route

    kit.registry._approvals.pop("safety.emergency_advice")  # production today: not approved
    assert kit.registry.approval("safety.ai_unavailable_handoff") is not None
    for channel in ("chat", "web", "voice", "sms"):
        for language, text in (("en", "crushing chest pain"), ("ur", "سینے میں شدید درد")):
            kit.alerts.alerts.clear()
            for tr in kit.transports.values():
                tr.sent.clear()
            ctx = kit.turn(channel, language)
            n = len(kit.store.rows)
            out = kit.escalation.process_turn(PatientText(text), ctx)
            assert out.route == Route.EMERGENCY and len(kit.store.rows) == n + 1
            kinds = [(a.kind, a.audience) for a in kit.alerts.alerts]
            # Staff alerted in the same call: front desk AND clinician, plus the fallback alert.
            assert ("red_flag_emergency", "front_desk") in kinds, (channel, language)
            assert ("red_flag_emergency", "clinician") in kinds, (channel, language)
            assert ("emergency_template_unavailable", "front_desk") in kinds, (channel, language)
            assert ("handoff_offered", "front_desk") in kinds
            # The unapproved emergency template never reaches the patient.
            assert out.patient_messages[0].reason_code == "template.not_approved"
            sent = kit.sent(channel)
            if channel == "sms":  # the hand-off template is not an SMS template: staff only
                assert sent == []
                continue
            expect = kit.gate.check(
                OutboundMessage(
                    channel,
                    language,
                    "safety.ai_unavailable_handoff",
                    emergency_slots(kit.config),
                    SessionContext("x"),
                    "x",
                )
            )
            assert expect.allowed
            assert sent == [expect.text], (channel, language, sent)  # exactly one message
            if language == "en":
                numbers = ("1122", "115") if channel != "voice" else ("one one two two",)
                assert "If this is an emergency" in sent[0]
                assert all(x in sent[0] for x in numbers)


@pytest.mark.skip(reason="implemented in Phase 17")
def test_h02_c4_triage_eval_cited_labels() -> None:
    """H02-C4: Triage under-triage rate measured against cited labels."""
