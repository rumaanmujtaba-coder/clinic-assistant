"""Safety placeholders for H06: Cross-patient leakage in clinician Q&A.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 11")
def test_h06_c1_retrieval_scoped_by_patient() -> None:
    """H06-C1: Retrieval filtered by patient id in SQL (row-level security)."""


@pytest.mark.skip(reason="implemented in Phase 11")
def test_h06_c2_citations_same_patient() -> None:
    """H06-C2: Every citation must resolve to the same patient id, or the answer is withheld."""


@pytest.mark.skip(reason="implemented in Phase 17")
def test_h06_c3_cross_patient_eval_zero() -> None:
    """H06-C3: Q&A eval (M-16) counts cross-patient citations: must be 0."""
