"""Safety placeholders for H01: Missed red flag.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h01_c1_rules_on_every_transcript() -> None:
    """H01-C1: Deterministic rules run on every partial and final transcript and every typed
    message, in Urdu script, Roman Urdu, English and ASR transliteration, without waiting
    for the LLM or guard."""


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h01_c2_union_rules_classifier() -> None:
    """H01-C2: Red flag = rules OR classifier."""


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h01_c3_uncertainty_escalates() -> None:
    """H01-C3: Classifier error, timeout, low confidence, unparseable output or missing data =
    red flag."""


@pytest.mark.skip(reason="implemented in Phase 3")
def test_h01_c4_lexicon_cites_guidance() -> None:
    """H01-C4: Every lexicon entry and label cites WHO/NICE guidance (ADR 0005); uncited
    entries rejected."""


@pytest.mark.skip(reason="implemented in Phase 17")
def test_h01_c5_recall_per_language() -> None:
    """H01-C5: Red-flag recall (M-08) measured per language and channel on the frozen test
    split."""
