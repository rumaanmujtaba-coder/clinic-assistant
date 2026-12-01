"""Safety placeholders for H17: A safety alert is missed or misread in the UI.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h17_c1_reserved_colour_icon_text() -> None:
    """H17-C1: Reserved red-flag colour, always with icon + text; never colour alone."""


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h17_c2_alert_needs_action() -> None:
    """H17-C2: Red-flag alerts cannot be dismissed without an action (take over, assign, call);
    audited."""


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h17_c3_escalations_pinned_top() -> None:
    """H17-C3: Front-desk queue sorted by urgency; escalations pinned at the top."""


@pytest.mark.skip(reason="implemented in Phase 13")
def test_h17_c4_unacknowledged_renotify() -> None:
    """H17-C4: An unacknowledged alert re-notifies and escalates after a timeout."""
