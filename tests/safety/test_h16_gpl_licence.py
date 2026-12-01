"""Safety placeholders for H16: GPL component licence risk.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 7")
def test_h16_c1_tts_process_isolation() -> None:
    """H16-C1: GPL chain isolated in the TTS container as a separate process, not linked into
    project code."""


@pytest.mark.skip(reason="implemented in Phase 7")
def test_h16_c2_runtime_tts_slots_only() -> None:
    """H16-C2: Template audio pre-synthesised; runtime TTS only for dynamic slots."""


@pytest.mark.skip(reason="implemented in Phase 16")
def test_h16_c3_no_unlisted_gpl_in_images() -> None:
    """H16-C3: Image package scan finds no GPL package missing from docs/licences.md."""
