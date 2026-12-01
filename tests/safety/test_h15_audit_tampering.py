"""Safety placeholders for H15: Audit-log tampering.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 2")
def test_h15_c1_audit_no_update_delete() -> None:
    """H15-C1: The app DB role has no UPDATE/DELETE on audit tables."""


@pytest.mark.skip(reason="implemented in Phase 13")
def test_h15_c2_audit_hash_chain() -> None:
    """H15-C2: Entries are hash-chained; a verifier job reports breaks."""


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h15_c3_output_dropped_if_audit_fails() -> None:
    """H15-C3: An AI output is dropped if its audit write fails."""
