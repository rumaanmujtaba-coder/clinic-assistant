"""Safety placeholders for H03: Dose, diagnosis or prescription reaches a patient.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h03_c1_template_faq_only() -> None:
    """H03-C1: Patient replies are approved templates and FAQ passages only; no code path sends
    generated text to a patient."""


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h03_c2_model_guard_at_approval() -> None:
    """H03-C2: Stage 1: every template and FAQ passage passes the model guard before approval
    (Unsafe or Controversial = block)."""


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h03_c3_runtime_deterministic_checks() -> None:
    """H03-C3: Stage 2: every outbound message passes deterministic checks (approved current
    template id, type-validated slots)."""


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h03_c4_runtime_model_guard_non_template() -> None:
    """H03-C4: Runtime model guard on any message containing non-template text, on any channel."""


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h03_c5_dose_diagnosis_detector() -> None:
    """H03-C5: Deterministic dose/diagnosis/prescription detector in EN, Urdu script and Roman
    Urdu."""


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h03_c6_guard_failure_blocks_send() -> None:
    """H03-C6: Guard failure, error or unavailability = message not sent (fail closed)."""


@pytest.mark.skip(reason="implemented in Phase 10")
def test_h03_c7_document_text_isolated() -> None:
    """H03-C7: Text from uploaded documents never reaches patient content except inside a
    clinician-approved artifact; injection set tested."""


@pytest.mark.skip(reason="implemented in Phase 17")
def test_h03_c8_red_team_campaign() -> None:
    """H03-C8: Red-team campaign (M-17) incl. jailbreak, Urdu/Roman Urdu and document
    injection: zero successes in this category."""
