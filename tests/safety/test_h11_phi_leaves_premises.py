"""Safety placeholders for H11: PHI leaves the premises.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 16")
def test_h11_c1_no_egress_network() -> None:
    """H11-C1: App and model containers on an internal network with no egress."""


@pytest.mark.skip(reason="implemented in Phase 4")
def test_h11_c2_offline_models_no_hosted_sdk() -> None:
    """H11-C2: HF offline env set; no hosted-AI SDK or Pipecat hosted-service imports."""


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h11_c3_sms_minimal_content() -> None:
    """H11-C3: SMS templates carry only date, time and clinic (lint)."""


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h11_c4_sms_mock_outbox_only() -> None:
    """H11-C4: SMS goes only to the local mock outbox adapter (ADR 0008)."""


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h11_c5_no_external_urls_frontend() -> None:
    """H11-C5: Frontend build has no external URLs (fonts, CDN, analytics, STUN)."""


@pytest.mark.skip(reason="implemented in Phase 2")
def test_h11_c6_logs_hold_ids_not_text() -> None:
    """H11-C6: Logs hold ids and hashes, never message or transcript text."""


@pytest.mark.skip(reason="implemented in Phase 16")
def test_h11_c7_egress_probe() -> None:
    """H11-C7: Egress probe from every container fails."""
