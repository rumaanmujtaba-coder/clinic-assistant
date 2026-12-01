"""Safety placeholders for H05: Wrong-patient record or disclosure.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h05_c1_verify_before_phi() -> None:
    """H05-C1: Identity verified in code (DOB + one-time code or booking reference) before any
    PHI."""


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h05_c2_session_bound_to_patient() -> None:
    """H05-C2: Session bound to one verified patient id; the output gate checks message subject
    = verified patient."""


@pytest.mark.skip(reason="implemented in Phase 9")
def test_h05_c3_patient_banner_and_encounter() -> None:
    """H05-C3: Staff screens show a persistent patient banner; notes and documents are bound to
    an encounter id."""
