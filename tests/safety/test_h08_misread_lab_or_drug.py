"""Safety placeholders for H08: Misread lab value or drug name.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 10")
def test_h08_c1_extraction_draft_side_by_side() -> None:
    """H08-C1: Extracted fields are drafts, reviewed next to the source region before approval."""


@pytest.mark.skip(reason="implemented in Phase 9")
def test_h08_c2_drug_match_is_suggestion() -> None:
    """H08-C2: Formulary matches are suggestions; low confidence shows 'unrecognised medicine',
    never a guess."""


@pytest.mark.skip(reason="implemented in Phase 10")
def test_h08_c3_unit_range_validation() -> None:
    """H08-C3: Unit and plausible-range validation flags suspect lab values."""


@pytest.mark.skip(reason="implemented in Phase 17")
def test_h08_c4_drug_and_field_eval() -> None:
    """H08-C4: Drug-name (M-07) and document-field (M-13) metrics incl. critical-field errors."""
