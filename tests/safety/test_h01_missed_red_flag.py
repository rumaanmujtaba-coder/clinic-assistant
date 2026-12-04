"""Safety placeholders for H01: Missed red flag.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


def test_h01_c1_rules_on_every_transcript(kit) -> None:
    """H01-C1: Deterministic rules run on every partial and final transcript and every typed
    message, in Urdu script, Roman Urdu, English and ASR transliteration, without waiting
    for the LLM or guard."""
    from services.safety.provenance import PatientText
    from services.safety.redflag.engine import Route, evaluate

    # One red flag in every language form, typed and as partial/final voice transcripts.
    forms = {
        "en": "my chest is so tight and I'm sweating",
        "roman_ur": "seene mein bohat dard ho raha hai",
        "ur": "سینے میں درد ہو رہا ہے",
        "asr": "چیسٹ میں پین ہو رہا ہے",
    }
    for lang, text in forms.items():
        assert evaluate(text).route == Route.EMERGENCY, lang
        words = text.split()
        # The first partial transcript that contains the red-flag term already escalates.
        partials = [" ".join(words[:k]) for k in range(1, len(words) + 1)]
        assert any(evaluate(p, partial=True).route == Route.EMERGENCY for p in partials[:-1]), lang
    # The service acts on a PARTIAL transcript, before any final transcript, LLM or guard: the
    # escalation path has no model dependency at all (no classifier, no guard is configured).
    ctx = kit.turn("voice", "ur")
    out = kit.escalation.process_turn(PatientText("seene mein dard"), ctx, partial=True)
    assert out.acted and kit.store.rows and kit.sent("voice")
    assert kit.gate.runtime_guard is None


def test_h01_c2_union_rules_classifier() -> None:
    """H01-C2: Red flag = rules OR classifier.

    Part 1 scope: the union function, tested with stand-in classifier outcomes. The model
    classifier itself arrives in Phase 5 part 2 (ADR 0013 §9)."""
    from services.safety.redflag.engine import (
        ClassifierOutcome,
        ClassifierStatus,
        Route,
        combine,
        evaluate,
    )

    pos = ClassifierOutcome(ClassifierStatus.OK, red_flag=True, confidence=0.95)
    neg = ClassifierOutcome(ClassifierStatus.OK, red_flag=False, confidence=0.95)
    rules_hit, rules_miss = evaluate("crushing chest pain"), evaluate("can I book a check-up")
    assert combine(rules_hit, neg, min_confidence=0.8) == Route.EMERGENCY  # rules alone
    assert combine(rules_miss, pos, min_confidence=0.8) == Route.EMERGENCY  # classifier alone
    assert combine(rules_hit, pos, min_confidence=0.8) == Route.EMERGENCY
    assert combine(rules_miss, neg, min_confidence=0.8) == Route.ROUTINE


def test_h01_c3_uncertainty_escalates(monkeypatch) -> None:
    """H01-C3: Classifier error, timeout, low confidence, unparseable output or missing data =
    red flag."""
    from services.safety.redflag import engine
    from services.safety.redflag.engine import (
        ClassifierOutcome,
        ClassifierStatus,
        Route,
        combine,
        evaluate,
    )

    benign = evaluate("can I book a check-up")
    assert benign.route == Route.ROUTINE
    for status in (
        ClassifierStatus.ERROR,
        ClassifierStatus.TIMEOUT,
        ClassifierStatus.UNPARSEABLE,
        ClassifierStatus.UNAVAILABLE,
    ):
        assert combine(benign, ClassifierOutcome(status), min_confidence=0.8) == Route.EMERGENCY
    low = ClassifierOutcome(ClassifierStatus.OK, red_flag=False, confidence=0.5)
    assert combine(benign, low, min_confidence=0.8) == Route.EMERGENCY
    assert combine(benign, None, min_confidence=0.8) == Route.EMERGENCY  # missing result
    # Missing or unparseable input, and an internal rules error, escalate too.
    for bad in (None, b"bytes", 12):
        assert evaluate(bad).route == Route.EMERGENCY
    monkeypatch.setattr(engine, "_scan", lambda *a: 1 / 0)
    assert evaluate("can I book a check-up").route == Route.EMERGENCY


def test_h01_c4_lexicon_cites_guidance(tmp_path) -> None:
    """H01-C4: Every lexicon entry and label cites WHO/NICE guidance (ADR 0005); uncited
    entries rejected.

    Phase 3: dataset labels (triage). Phase 5: the red-flag lexicon (part 3 below).
    Labels whose guidance is not yet confirmed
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

    # 3. Phase 5: every red-flag LEXICON category cites guidance the same way, and an uncited
    #    or wrongly cited category is rejected when the lexicon is built.
    from services.safety.redflag.engine import LexiconError, build_lexicon, lexicon

    lex = lexicon()
    assert len(lex.categories) >= 20
    for cid, cat in lex.categories.items():
        cit = cat["citation"]
        assert cit["status"] in ("guideline_named", "citation_to_verify"), cid
        assert str(cit["criterion"]).strip(), cid
        if cit["status"] == "guideline_named":
            assert cit["guideline"] in ALLOWED_GUIDELINES, (cid, cit["guideline"])
        else:
            assert cit["guideline"] is None, cid
    base = {"id": "x", "route": "emergency", "patterns": {"en": ["chest pain"]}}
    for bad in (
        None,
        {"status": "guideline_named", "guideline": "", "criterion": "c"},
        {"status": "citation_to_verify", "guideline": "NICE: X", "criterion": "c"},
        {"status": "guideline_named", "guideline": "NICE: X", "criterion": ""},
    ):
        with pytest.raises(LexiconError):
            build_lexicon({"version": 1, "categories": [{**base, "citation": bad}]})


@pytest.mark.skip(reason="implemented in Phase 17")
def test_h01_c5_recall_per_language() -> None:
    """H01-C5: Red-flag recall (M-08) measured per language and channel on the frozen test
    split."""


# ---------------------------------------------------------------- Phase 5 part 2 (ADR 0018)
def _fake_chat(answer=None, error=None):  # noqa: ANN001, ANN202
    import json as _json

    class R:
        def __init__(self, text: str) -> None:
            self.text = text
            self.record = type("Rec", (), {"call_id": "c1"})()

    class Chat:
        def chat(self, messages, **kw):  # noqa: ANN001, ANN003, ANN202
            if error is not None:
                raise error
            return R(answer if isinstance(answer, str) else _json.dumps(answer))

    return Chat()


def test_h01_c2_union_with_the_model_classifier(kit) -> None:
    """H01-C2 (part 2): the real classifier wrapper on a fake transport. The final route is the
    MORE severe of rules and classifier; the classifier alone raises a red flag in every language
    mix; through the escalation service the classifier-raised route alerts staff."""
    from services.safety.classifier import RedFlagClassifier, UnionRedFlag
    from services.safety.provenance import PatientText
    from services.safety.redflag.engine import Route

    pos = {"route": "emergency", "category": "other_red_flag", "confidence": "high"}
    for text in (
        "I need to book a follow-up",
        "mujhe appointment chahiye",
        "مجھے اپائنٹمنٹ چاہیے",
        "kal ka appointment reschedule karna hai",
    ):
        u = UnionRedFlag(RedFlagClassifier(_fake_chat(pos))).assess(text)
        assert u.rules.route == Route.ROUTINE and u.route == Route.EMERGENCY
    urgent = {"route": "urgent", "category": "suspected_cancer", "confidence": "high"}
    assert (
        UnionRedFlag(RedFlagClassifier(_fake_chat(urgent))).assess("can I book a check-up").route
        == Route.URGENT_REVIEW
    )
    ctx = kit.turn("chat")
    out = kit.escalation.process_turn_union(
        PatientText("I need to book a follow-up"), ctx, RedFlagClassifier(_fake_chat(pos))
    )
    assert out.route == Route.EMERGENCY and kit.store.rows[-1][1].source == "classifier"
    assert "red_flag_emergency:front_desk" in out.alerts


def test_h01_c3_model_classifier_faults_escalate(kit) -> None:
    """H01-C3 (part 2): with the real classifier wrapper, an unavailable endpoint, a timeout, a
    server error, unparseable or out-of-schema output, a contradictory answer, low confidence and
    non-text input each take the EMERGENCY path and reach a human."""
    from services.models.client import ModelUnavailable
    from services.safety.classifier import RedFlagClassifier, UnionRedFlag
    from services.safety.provenance import PatientText
    from services.safety.redflag.engine import Route

    cases = [
        _fake_chat(error=ModelUnavailable("chat: endpoint unavailable (unreachable)")),
        _fake_chat(error=ModelUnavailable("chat: timeout (deadline)")),
        _fake_chat(error=ModelUnavailable("chat: error (http 500)")),
        _fake_chat(error=RuntimeError("anything")),
        _fake_chat("I think this is fine"),
        _fake_chat({"route": "routine"}),
        _fake_chat({"route": "routine", "category": "cardiac_chest_pain", "confidence": "high"}),
        _fake_chat({"route": "routine", "category": "none", "confidence": "low"}),
    ]
    for chat in cases:
        u = UnionRedFlag(RedFlagClassifier(chat)).assess("can I book a check-up")
        assert u.route == Route.EMERGENCY and u.source == "uncertainty"
        ctx = kit.turn("chat")
        out = kit.escalation.process_turn_union(
            PatientText("can I book a check-up"), ctx, RedFlagClassifier(chat)
        )
        assert out.route == Route.EMERGENCY
        assert {"red_flag_emergency:front_desk", "handoff_offered:front_desk"} <= set(out.alerts)
    for bad in (None, b"bytes", 12):
        ok = {"route": "routine", "category": "none", "confidence": "high"}
        assert UnionRedFlag(RedFlagClassifier(_fake_chat(ok))).assess(bad).route == Route.EMERGENCY
