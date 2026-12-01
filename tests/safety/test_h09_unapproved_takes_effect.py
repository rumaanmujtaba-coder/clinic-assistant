"""Safety placeholders for H09: Unapproved clinical output takes effect.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 2")
def test_h09_c1_transitions_via_db_functions() -> None:
    """H09-C1: State transitions only through SECURITY DEFINER functions; AI/worker DB roles
    have no approve grant."""


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h09_c2_effect_points_recheck() -> None:
    """H09-C2: Every point of effect (outbox, filing, scheduler) re-checks approved state and
    version hash in the same transaction."""


@pytest.mark.skip(reason="implemented in Phase 2")
def test_h09_c3_approved_content_immutable() -> None:
    """H09-C3: Approved versions are immutable (trigger)."""


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h09_c4_each_effect_refuses_draft() -> None:
    """H09-C4: For each artifact type and effect, a draft is refused."""
