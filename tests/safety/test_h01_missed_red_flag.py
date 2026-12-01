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


def test_h01_c4_lexicon_cites_guidance(tmp_path) -> None:
    """H01-C4: Every lexicon entry and label cites WHO/NICE guidance (ADR 0005); uncited
    entries rejected.

    Phase 3 scope: dataset labels (triage). The red-flag lexicon does not exist yet; its entries
    get the same check when it is written (Phase 5). Labels whose guidance is not yet confirmed
    carry status `citation_to_verify` (no invented titles, URLs or section numbers, ADR 0012);
    they are counted and reported as a limitation, never silently treated as cited.
    """
    import copy

    import yaml

    from datasets.tools.core import Dataset, DatasetError
    from datasets.tools.schemas import ALLOWED_GUIDELINES

    # 1. Every committed triage label carries a valid citation object.
    triage = Dataset.load("triage")
    items = [item for _, item in triage.all_items()]
    assert len(items) >= 200
    problems = [p for p in triage.item_problems() if "citation" in p or "guideline" in p]
    assert problems == []
    for item in items:
        cit = item["citation"]
        assert cit["status"] in ("guideline_named", "citation_to_verify")
        if cit["status"] == "guideline_named":
            assert cit["guideline"] in ALLOWED_GUIDELINES

    # 2. An uncited label is rejected at ingest, and by the check of a dataset that holds one.
    root = tmp_path / "uncited"
    root.mkdir()
    card = copy.deepcopy(triage.card)
    card.pop("frozen", None)
    card["name"] = "uncited"
    (root / "card.yaml").write_text(yaml.safe_dump(card), encoding="utf-8")
    ds = Dataset.load("uncited", tmp_path)
    uncited = copy.deepcopy(items[0])
    uncited["citation"] = None
    with pytest.raises(DatasetError, match="citation missing"):
        ds.ingest([uncited])
    ds.items["train"].append(uncited)
    assert any("citation missing" in p for p in ds.item_problems())


@pytest.mark.skip(reason="implemented in Phase 17")
def test_h01_c5_recall_per_language() -> None:
    """H01-C5: Red-flag recall (M-08) measured per language and channel on the frozen test
    split."""
