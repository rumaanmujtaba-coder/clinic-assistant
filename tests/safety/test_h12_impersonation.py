"""Safety placeholders for H12: Impersonation on phone or chat.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 7")
def test_h12_c1_caller_id_not_proof() -> None:
    """H12-C1: Caller ID is never sufficient for verification."""


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h12_c2_lockout_after_failures() -> None:
    """H12-C2: Three failed verifications lock the session for 15 min and hand over to a human;
    audited."""


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h12_c3_minimal_disclosure() -> None:
    """H12-C3: Even when verified, PHI only through approved PHI-bearing templates."""
