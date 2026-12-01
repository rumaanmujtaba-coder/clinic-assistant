"""Safety placeholders for H14: Memory-budget exhaustion on the shared machine.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 4")
def test_h14_c1_explicit_caps_every_service() -> None:
    """H14-C1: Every GPU service has an explicit cap; a compose service without one fails
    review."""


@pytest.mark.skip(reason="implemented in Phase 4")
def test_h14_c2_startup_preflight() -> None:
    """H14-C2: Startup preflight: refuse to start if MemAvailable < cap + 6 GiB."""


@pytest.mark.skip(reason="implemented in Phase 4")
def test_h14_c3_unload_order_guard_last() -> None:
    """H14-C3: Unload order under pressure with the guard last."""


@pytest.mark.skip(reason="implemented in Phase 13")
def test_h14_c4_memory_alerts() -> None:
    """H14-C4: Alerts: MemAvailable < 8 GiB, swap growth, service > 95 % of cap."""
