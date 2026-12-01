"""Safety placeholders for H13: An outage makes the front desk unreachable.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h13_c1_non_ai_paths_no_gpu() -> None:
    """H13-C1: Web booking, DTMF menu, transfer and callback queue have no GPU service
    dependency."""


@pytest.mark.skip(reason="implemented in Phase 16")
def test_h13_c2_degradation_rows_fault_injection() -> None:
    """H13-C2: Fault injection for every row of the degradation table (M-18)."""


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h13_c3_static_fallback_page() -> None:
    """H13-C3: Static fallback page with the clinic phone number."""


@pytest.mark.skip(reason="implemented in Phase 7")
def test_h13_c4_pbx_overflow_documented() -> None:
    """H13-C4: SIP: PBX overflow to the front desk when the voice service is down."""
