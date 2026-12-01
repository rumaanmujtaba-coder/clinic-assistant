"""Safety placeholders for H07: Hallucinated note content.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 9")
def test_h07_c1_note_is_draft() -> None:
    """H07-C1: Notes are drafts until the treating clinician approves them."""


@pytest.mark.skip(reason="implemented in Phase 9")
def test_h07_c2_statements_linked_to_source() -> None:
    """H07-C2: Every note statement links to a transcript span; unsupported statements are
    highlighted."""


@pytest.mark.skip(reason="implemented in Phase 17")
def test_h07_c3_faithfulness_eval() -> None:
    """H07-C3: Faithfulness (M-11) measured on synthetic consultations."""
