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


@pytest.mark.skip(reason="implemented in Phase 17")
def test_h02_c4_triage_eval_cited_labels() -> None:
    """H02-C4: Triage under-triage rate measured against cited labels."""
