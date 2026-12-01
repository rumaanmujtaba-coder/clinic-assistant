"""Safety placeholders for H10: An automated component downgrades or closes an escalation.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 2")
def test_h10_c1_escalations_append_only() -> None:
    """H10-C1: Escalations are append-only; no UPDATE/DELETE grants."""


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h10_c2_clinician_only_resolution() -> None:
    """H10-C2: Only a clinician-role endpoint can add a resolution (new entry with a reason);
    the original is unchanged."""


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h10_c3_pipeline_cannot_lower() -> None:
    """H10-C3: Classifier, guard, triage and configuration cannot lower an escalation (union
    logic, urgency floor)."""
