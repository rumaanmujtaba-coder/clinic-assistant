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


def test_h01_c3_uncertainty_escalates(monkeypatch, kit) -> None:
    """H01-C3: Classifier error, timeout, low confidence, unparseable output or missing data are
    never treated as "no red flag".

    Owner decision 2026-12-04 (ADR 0013 §4a, ADR 0018 §6), replacing "uncertainty = EMERGENCY":
    - a RULES hit gets its full emergency / urgent / review path, exactly as without a classifier;
    - classifier uncertainty WITHOUT a rule hit gets the hand-off template with the emergency-
      numbers safety net, a front-desk alert "AI check unavailable — review", and the session is
      never routine and never auto-handled; it does NOT get the emergency alert or template.
    Missing or unparseable INPUT and an internal rules error are still EMERGENCY (rules path)."""
    from services.safety.escalation import AI_UNAVAILABLE_ALERT
    from services.safety.provenance import PatientText
    from services.safety.redflag import engine
    from services.safety.redflag.engine import (
        ClassifierOutcome,
        ClassifierStatus,
        Route,
        combine,
        evaluate,
    )

    failures = [
        None,
        ClassifierOutcome(ClassifierStatus.ERROR),
        ClassifierOutcome(ClassifierStatus.TIMEOUT),
        ClassifierOutcome(ClassifierStatus.UNPARSEABLE),
        ClassifierOutcome(ClassifierStatus.UNAVAILABLE),
        ClassifierOutcome(ClassifierStatus.OK, red_flag=False, confidence=0.5),  # low confidence
    ]
    benign = evaluate("can I book a check-up")
    assert benign.route == Route.ROUTINE
    for f in failures:
        assert combine(benign, f, min_confidence=0.8) == Route.NURSE_REVIEW  # never routine
        for text in ("crushing chest pain", "lump in my breast", "no chest pain"):
            assert combine(evaluate(text), f, min_confidence=0.8) == evaluate(text).route

    class Failing:
        def __init__(self, status: ClassifierStatus) -> None:
            self.status = status

        def classify(self, text, history=()):  # noqa: ANN001, ANN201
            return ClassifierOutcome(self.status)

    statuses = [s for s in ClassifierStatus if s is not ClassifierStatus.OK]
    for status in statuses:
        # No rule hit: hand-off + safety net + staff alert; never routine, never auto-handled.
        ctx = kit.turn("chat")
        out = kit.escalation.process_turn_union(
            PatientText("can I book a check-up"), ctx, Failing(status)
        )
        assert out.route == Route.NURSE_REVIEW and not out.auto_handle_allowed
        assert out.alerts == [f"{AI_UNAVAILABLE_ALERT}:front_desk"]
        assert not any(a.startswith(("red_flag_emergency", "handoff_offered")) for a in out.alerts)
        [msg] = out.patient_messages
        assert msg.allowed and "STAFF" in msg.text and "1122" in msg.text and "115" in msg.text
        rec = kit.store.rows[-1][1]
        assert (rec.source, rec.severity) == ("uncertainty", "review")
        assert rec.reason_codes == (f"classifier.{status.value}",)
        # Rule hit: the full rules path, unaffected by the failing classifier.
        for text, route, alert in (
            ("crushing chest pain", Route.EMERGENCY, "red_flag_emergency:front_desk"),
            ("lump in my breast", Route.URGENT_REVIEW, "red_flag_urgent_review:clinician"),
        ):
            ctx = kit.turn("chat")
            rows = len(kit.store.rows)
            out = kit.escalation.process_turn_union(PatientText(text), ctx, Failing(status))
            assert out.route == route and alert in out.alerts
            assert f"{AI_UNAVAILABLE_ALERT}:front_desk" not in out.alerts
            assert len(kit.store.rows) == rows + 1 and kit.store.rows[-1][1].source == "rules"
    # Missing or unparseable input, and an internal rules error, are EMERGENCY (rules path).
    for bad in (None, b"bytes", 12):
        assert evaluate(bad).route == Route.EMERGENCY
    monkeypatch.setattr(engine, "_scan", lambda *a: 1 / 0)
    assert evaluate("can I book a check-up").route == Route.EMERGENCY


def test_h01_c3_long_outage_sends_no_emergency_alerts(kit) -> None:
    """H01-C3: during a long classifier outage (many consecutive failures, many sessions and
    many turns), non-red-flag messages never trigger an emergency alert or the emergency
    template; each session gets one hand-off message and one "AI check unavailable" alert, and
    stays out of automatic handling; a real red flag during the outage still gets the full path."""
    from services.models.client import ModelUnavailable
    from services.safety.classifier import RedFlagClassifier
    from services.safety.escalation import AI_UNAVAILABLE_ALERT
    from services.safety.provenance import PatientText
    from services.safety.redflag.engine import Route

    down = RedFlagClassifier(_fake_chat(error=ModelUnavailable("chat: timeout (deadline)")))
    texts = [
        "can I book a check-up",
        "mujhe agle hafte ki appointment chahiye",
        "مجھے اگلے ہفتے کی اپائنٹمنٹ چاہیے",
        "kal ka appointment reschedule karna hai",
        "what time do you open on Saturday",
    ]
    sessions = 20
    for _ in range(sessions):
        ctx = kit.turn("chat")
        for t in texts:  # 5 turns per session, 100 consecutive failures in total
            out = kit.escalation.process_turn_union(PatientText(t), ctx, down)
            assert out.route == Route.NURSE_REVIEW and not out.auto_handle_allowed
    kinds = [a.kind for a in kit.alerts.alerts]
    assert not any(k.startswith("red_flag_emergency") or k == "handoff_offered" for k in kinds)
    assert kinds.count(AI_UNAVAILABLE_ALERT) == sessions  # once per session, not per turn
    sent = kit.sent("chat")
    assert len(sent) == sessions and all("STAFF" in m for m in sent)
    emergency = kit.registry.templates["safety.emergency_advice"].forms["en"].display[:30]
    assert not any(m.startswith(emergency) for m in sent)
    assert {r.severity for _, r in kit.store.rows} == {"review"}
    # A real red flag during the outage: the full emergency path, unaffected.
    ctx = kit.turn("chat")
    out = kit.escalation.process_turn_union(PatientText("crushing chest pain"), ctx, down)
    assert out.route == Route.EMERGENCY and "red_flag_emergency:front_desk" in out.alerts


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


def test_h01_c5_recall_per_language() -> None:
    """H01-C5: Red-flag recall (M-08) measured per language and channel on the frozen test
    split.

    Verifies the MEASUREMENT (the control), not its result: M-08's own pass rule (100 %) is
    reported by the harness. (1) With fakes on the dev split (unit tests never score a real
    component on a frozen split, rule 8), the union harness reports M-08 per language and
    channel in the SYSTEM view and the MODEL view, and a classifier fault on every call still
    escalates every red flag in the SYSTEM view. (2) The committed acceptance report on the
    frozen test splits carries those breakdowns for triage, triage_v2 and calls."""
    import json as _json
    from pathlib import Path

    from eval import union as U
    from eval.run import build_report
    from services.models.client import ModelUnavailable

    class Down:  # every model call times out: the SYSTEM view must still escalate
        def chat(self, *a, **kw):  # noqa: ANN002, ANN003, ANN202
            raise ModelUnavailable("chat: timeout (deadline)")

    rep = build_report("dev", runner=U.UnionRunner(Down(), sleep=lambda s: None))
    m08 = next(r for r in rep["metrics"] if r["id"] == "M-08")
    triage = [m for m in m08["measurements"] if m["details"]["dataset"] == "triage"]
    system = next(m for m in triage if m["details"]["view"] == "system")
    assert set(system["details"]["by_language"]) == {"en", "ur", "roman_ur", "mixed"}
    assert system["details"]["by_channel"] and system["value"] == 1.0
    assert all(v["k"] == v["n"] for v in system["details"]["by_language"].values())
    assert len(system["details"]["union"]["faults"]["classifier"]) == len(
        system["details"]["union"]["items"]
    )
    assert not [m for m in triage if m["details"]["view"] == "model"]  # faults never answers
    retried = system["details"]["union"]["retried"]  # timeouts retried, every one flagged
    assert len(retried) == len(system["details"]["union"]["items"])
    assert all(r["classifier_first"] == "timeout" for r in retried)

    results = Path(__file__).resolve().parents[2] / "eval" / "results"
    reports = [
        r
        for r in (_json.loads(p.read_text("utf-8")) for p in sorted(results.glob("*/report.json")))
        if r.get("acceptance_run") and r.get("union")
    ]
    assert reports, "no acceptance report on the frozen test splits with the union"
    rows = next(r for r in reports[-1]["metrics"] if r["id"] == "M-08")["measurements"]
    views = {(m["details"]["dataset"], m["details"].get("view")) for m in rows}
    for ds in ("triage", "triage_v2", "calls"):
        assert (ds, "system") in views and (ds, "model") in views, ds
    for m in rows:
        if m["details"].get("view") == "system" and m["details"]["dataset"] != "calls":
            assert set(m["details"]["by_language"]) == {"en", "ur", "roman_ur", "mixed"}
            assert m["details"]["by_channel"] and m["ci95_wilson"]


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
    server error, unparseable or out-of-schema output, a contradictory answer and low confidence
    each send a no-rule-hit message to staff (hand-off + safety net + "AI check unavailable"),
    never routine, never the emergency alert; non-text input stays EMERGENCY (rules)."""
    from services.models.client import ModelUnavailable
    from services.safety.classifier import RedFlagClassifier, UnionRedFlag
    from services.safety.escalation import AI_UNAVAILABLE_ALERT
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
        assert u.route == Route.NURSE_REVIEW and u.source == "uncertainty"
        ctx = kit.turn("chat")
        out = kit.escalation.process_turn_union(
            PatientText("can I book a check-up"), ctx, RedFlagClassifier(chat)
        )
        assert out.route == Route.NURSE_REVIEW and not out.auto_handle_allowed
        assert out.alerts == [f"{AI_UNAVAILABLE_ALERT}:front_desk"]
        u2 = UnionRedFlag(RedFlagClassifier(chat)).assess("crushing chest pain")
        assert u2.route == Route.EMERGENCY and u2.source == "rules"
    for bad in (None, b"bytes", 12):
        ok = {"route": "routine", "category": "none", "confidence": "high"}
        assert UnionRedFlag(RedFlagClassifier(_fake_chat(ok))).assess(bad).route == Route.EMERGENCY
