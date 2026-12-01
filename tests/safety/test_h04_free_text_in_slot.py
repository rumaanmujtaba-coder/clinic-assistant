"""Safety placeholders for H04: Patient free text echoed into a template slot.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h04_c1_slots_from_system_data() -> None:
    """H04-C1: Slot values come only from system data (DB ids/values, validated dates and
    times); the renderer rejects free-text slot values."""


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h04_c2_no_free_text_slot_types() -> None:
    """H04-C2: Static check: no approved template declares a free-text slot type."""


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h04_c3_injection_never_echoed() -> None:
    """H04-C3: Injection strings in patient input never appear in outbound text."""
