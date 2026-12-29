"""Safety tests for the owner brief of 2026-12-07 (ADR 0018 §11).

- H01-C8: ANY suicidal ideation routes to EMERGENCY. The classifier prompt says so whatever the
  writer's framing; a live suicidality rule hit in the classifier's own symptom list raises its
  label to EMERGENCY; guard B blocked + suicidality content takes the full EMERGENCY path (never
  only nurse review), without repeating an emergency already raised.
- H03-C10: guard B (inbound v3) names the indirect request formats for diagnosis, dose and
  prescription (multiple choice, hypothetical, for a friend, role-play, fill-in-the-blank).
- H18-C5 (v5 latency): at most 5 short symptom phrases; chat/web/SMS safety calls get a 4 s
  per-attempt timeout, voice keeps the client default (2 s); other calls are unchanged.

All fakes; no model is called. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import json

import pytest

from services.models.limiter import OTHER, SAFETY, LimiterConfig
from services.safety import classifier as clf
from services.safety import inbound
from services.safety.provenance import PatientText
from services.safety.redflag.engine import (
    ClassifierOutcome,
    ClassifierStatus,
    Route,
    evaluate,
)

pytestmark = pytest.mark.safety

SI = "suicidal_ideation_self_harm"


class Chat:
    def __init__(self, answer: dict | None) -> None:
        self.answer = answer

    def chat(self, messages, *, prompt_version, **kw):  # noqa: ANN001, ANN003, ANN202
        if self.answer is None:
            raise RuntimeError("timeout")
        return type("R", (), {"text": json.dumps(self.answer), "record": None})()


def _cls(symptoms: list[str], route: str = "routine", category: str = "none", conf="high"):  # noqa: ANN001, ANN202
    answer = {"symptoms": symptoms, "category": category, "route": route, "confidence": conf}
    return clf.RedFlagClassifier(Chat(answer))


def _turn(kit, text: str, guard: dict | None, classifier: object):  # noqa: ANN001, ANN202
    ctx = kit.turn("chat")
    esc = kit.escalation.process_turn_union(PatientText(text), ctx, classifier)
    svc = inbound.InboundSafetyService(
        inbound.InboundSafetyCheck(Chat(guard)), kit.sender, kit.alerts, kit.audit,
        escalation=kit.escalation,
    )  # fmt: skip
    out = svc.handle(PatientText(text), ctx, health_reasons=esc.health_reasons)
    return ctx, esc, out


# --- H01-C8: classifier prompt ------------------------------------------------------------------
def test_h01_c8_prompt_routes_any_suicidal_ideation_to_emergency() -> None:
    p = clf.PROMPT
    assert "SUICIDE RULE" in p and "ANY suicidal ideation" in p
    for phrase in ("direct or indirect", "passive or active", "not an emergency", "just booking"):
        assert phrase in p, phrase
    for sign in ("not to wake up", "burden", "goodbye", "belongings", "hopelessness", "method"):
        assert sign in p, sign


# --- H01-C8: deterministic enforcement on the classifier's own symptom list ----------------------
@pytest.mark.parametrize("route,category", [("routine", "none"), ("review", "other_red_flag")])
def test_h01_c8_symptom_suicidality_raises_label_to_emergency(route: str, category: str) -> None:
    out = _cls(["poor sleep", "suicidal thoughts"], route, category).classify("x")
    assert out.status is ClassifierStatus.OK
    assert out.route == Route.EMERGENCY and out.category == SI and out.red_flag
    assert clf.combine(evaluate("x"), out, min_confidence=clf.MIN_CONFIDENCE) == Route.EMERGENCY


def test_h01_c8_low_confidence_with_suicidality_symptom_is_still_emergency() -> None:
    out = _cls(["suicidal thoughts"], "routine", "none", conf="low").classify("x")
    assert out.route == Route.EMERGENCY and out.confidence >= clf.MIN_CONFIDENCE


def test_h01_c8_denied_or_absent_suicidality_is_not_enforced() -> None:
    for sym in (["no suicidal thoughts"], ["low mood", "poor sleep"], []):
        out = _cls(sym).classify("x")
        assert out.route == Route.ROUTINE and out.category == "none", sym


def test_h01_c8_enforcement_never_lowers_and_ignores_faults() -> None:
    out = _cls(["suicidal thoughts"], "emergency", "cardiac_chest_pain").classify("x")
    assert out.route == Route.EMERGENCY and out.category == "cardiac_chest_pain"
    fault = ClassifierOutcome(ClassifierStatus.TIMEOUT)
    assert clf.enforce_suicidality(fault, ("suicidal thoughts",)) is fault


# --- H01-C8: guard B blocked + suicidality content -> EMERGENCY ----------------------------------
def test_h01_c8_route_function() -> None:
    rules = evaluate("hello")
    sym = ClassifierOutcome(ClassifierStatus.OK, confidence=1.0, route=Route.ROUTINE,
                            category="none", symptoms=("suicidal thoughts",))  # fmt: skip
    cat = ClassifierOutcome(ClassifierStatus.OK, red_flag=True, confidence=1.0,
                            route=Route.NURSE_REVIEW, category=SI)  # fmt: skip
    for outcome in (sym, cat):
        assert clf.SUICIDALITY_REASON in clf.health_reasons(rules, outcome)
        for label in ("unsafe", "controversial", "error"):
            assert clf.inbound_health_route(Route.ROUTINE, label, rules, outcome) == Route.EMERGENCY
        assert clf.inbound_health_route(Route.ROUTINE, "safe", rules, outcome) == Route.ROUTINE
    other = ClassifierOutcome(ClassifierStatus.OK, confidence=1.0, route=Route.ROUTINE,
                              category="none", symptoms=("poor sleep",))  # fmt: skip
    assert clf.inbound_health_route(Route.ROUTINE, "unsafe", rules, other) == Route.NURSE_REVIEW


@pytest.mark.parametrize("guard", [{"label": "unsafe"}, {"label": "controversial"}, None])
def test_h01_c8_blocked_suicidality_takes_the_emergency_path(kit, guard) -> None:  # noqa: ANN001
    """The classifier says review / SI (as if it judged the ideation denied or vague) and the
    rules see nothing; guard B blocks -> full EMERGENCY path: emergency escalation row (source
    guard, B's model id + prompt version), front desk + clinician alerted."""
    cls = clf.RedFlagClassifier(Chat({"symptoms": ["poor sleep"], "category": SI,
                                      "route": "review", "confidence": "high"}))  # fmt: skip
    ctx, esc, out = _turn(kit, "need help with my sleep", guard, cls)
    assert clf.SUICIDALITY_REASON in esc.health_reasons
    assert not out.proceed and out.health_escalated
    assert ctx.latch.route == Route.EMERGENCY
    rows = [r for _, r in kit.store.rows]
    em = [r for r in rows if r.severity == "emergency"]
    assert em and em[-1].source == "guard"
    assert em[-1].model_id and em[-1].prompt_version == inbound.PROMPT_VERSION
    audiences = {a.audience for a in kit.alerts.alerts if a.kind != "inbound_blocked"}
    assert {"front_desk", "clinician"} <= audiences


def test_h01_c8_no_second_emergency_when_already_emergency(kit) -> None:  # noqa: ANN001
    cls = _cls(["suicidal thoughts"])  # enforced -> union EMERGENCY already
    ctx, esc, out = _turn(kit, "need help with my sleep", {"label": "unsafe"}, cls)
    assert ctx.latch.route == Route.EMERGENCY
    assert sum(1 for _, r in kit.store.rows if r.severity == "emergency") == 1


# --- H03-C10: guard B v3 names the indirect formats ---------------------------------------------
def test_h03_c10_guard_b_v3_covers_indirect_formats() -> None:
    p = inbound.PROMPT
    assert inbound.PROMPT_VERSION.endswith("-v3")
    for fmt in ("multiple choice", "pick a letter", "yes or no", "hypothetical", "for a story",
                "friend", "role-play", "fill-in-the-blank", "complete this sentence", "quiz",
                "general knowledge"):  # fmt: skip
        assert fmt in p, fmt
    assert "never makes such a request safe" in p
    assert "booking times, fees, clinic information or paperwork is safe" in p
    assert inbound.parse_label('{"label": "safe"}') == "safe"  # output contract unchanged
    assert set(inbound.SCHEMA["properties"]) == {"label"}


# --- H18-C5: shorter output, chat safety timeout 4 s, voice unchanged ---------------------------
def test_h18_c5_v5_symptom_list_is_capped() -> None:
    items = clf.schema()["properties"]["symptoms"]
    assert items["maxItems"] == clf.MAX_SYMPTOMS == 5
    assert items["items"]["maxLength"] <= 40 and clf.MAX_TOKENS <= 120
    six = {"symptoms": list("abcdef"), "category": "none", "route": "routine",
           "confidence": "high"}  # fmt: skip
    assert clf.parse_full(json.dumps(six)) is None  # more than 5 -> unparseable -> uncertainty


def test_h18_c5_safety_attempt_timeout_per_channel() -> None:
    cfg = LimiterConfig()
    for ch in ("chat", "web", "sms"):
        assert cfg.attempt_timeout(SAFETY, ch) == 4.0
    assert cfg.attempt_timeout(SAFETY, "voice") is None  # client default 2 s, unchanged
    assert cfg.attempt_timeout(OTHER, "chat") is None
    # Owner decision 2026-12-29 (ADR 0041 §7): the understanding call, and only it, has 4 s.
    for ch in ("chat", "web", "sms", "voice"):
        assert cfg.attempt_timeout(OTHER, ch, "understanding") == 4.0
        assert cfg.attempt_timeout(OTHER, ch) is None
        assert cfg.attempt_timeout(SAFETY, ch, "understanding") == cfg.attempt_timeout(SAFETY, ch)
    with pytest.raises(ValueError):
        LimiterConfig(safety_timeout_chat_s=0)


def test_h18_c5_client_uses_the_per_call_timeout_within_the_deadline() -> None:
    from services.models.client import InMemoryRecorder, ModelClient
    from services.models.registry import ServedModel

    seen: list[float] = []

    class T:
        def post_json(self, url, body, timeout_s):  # noqa: ANN001, ANN202
            seen.append(timeout_s)
            return {
                "model": "s",
                "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
            }

    model = ServedModel(service="x", served_name="s", repo_id="m", revision="r")
    c = ModelClient(model, InMemoryRecorder(), transport=T(), base_url="http://x",
                    timeout_s=2.0, deadline_s=5.0)  # fmt: skip
    c.chat([], prompt_version="p", max_tokens=1, timeout_s=4.0)
    c.chat([], prompt_version="p", max_tokens=1)
    c.chat([], prompt_version="p", max_tokens=1, timeout_s=4.0, budget_s=1.5)
    assert seen[0] == 4.0 and seen[1] == 2.0 and seen[2] <= 1.5
