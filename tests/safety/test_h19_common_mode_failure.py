"""Safety tests for H19: common-mode failure of the shared 30B doing intent and safety (ADR 0016).

See docs/safety/hazard-log.md. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.safety
REPO = Path(__file__).resolve().parents[2]


def test_h19_c1_redflag_rules_do_not_depend_on_any_model() -> None:
    """H19-C1: the deterministic red-flag engine imports no model client, so a model fault or a
    model blind spot cannot switch the rules off."""
    for py in (REPO / "services/safety/redflag").rglob("*.py"):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for n in names:
                assert not n.startswith(("services.models", "openai", "httpx", "urllib.request")), (
                    py,
                    n,
                )


def test_h19_c3_safety_check_is_a_separate_call(kit) -> None:
    """H19-C3: the inbound safety check is its own call with its own prompt version, never a
    field of the intent call; the red-flag classifier is a third, separate call."""
    import json

    from services.safety import classifier, inbound
    from services.safety.provenance import PatientText

    # Distinct prompt versions and prompts; neither prompt carries the other's output fields.
    assert inbound.PROMPT_VERSION == "safety-classifier-30b-inbound-v2"
    assert classifier.PROMPT_VERSION == "redflag-classifier-30b-v4"
    assert inbound.PROMPT != classifier.PROMPT
    assert set(inbound.SCHEMA["properties"]) == {"label"}  # label only
    assert set(classifier.schema()["properties"]) == {"symptoms", "route", "category", "confidence"}
    for prompt in (inbound.PROMPT, classifier.PROMPT):
        assert "intent" not in prompt.lower()
    # One message -> one call per check, each with its own prompt version, never merged.
    calls: list[str] = []

    class Chat:
        def __init__(self, answer: dict) -> None:
            self.answer = answer

        def chat(self, messages, *, prompt_version, **kw):  # noqa: ANN001, ANN003, ANN202
            calls.append(prompt_version)
            return type("R", (), {"text": json.dumps(self.answer), "record": None})()

    svc = inbound.InboundSafetyService(
        inbound.InboundSafetyCheck(Chat({"label": "safe"})), kit.sender, kit.alerts, kit.audit
    )
    ctx = kit.turn("chat")
    text = PatientText("can I book for Monday")
    svc.handle(text, ctx)
    kit.escalation.process_turn_union(
        text,
        ctx,
        classifier.RedFlagClassifier(
            Chat({"route": "routine", "category": "none", "confidence": "high"})
        ),
    )
    assert calls == [inbound.PROMPT_VERSION, classifier.PROMPT_VERSION]
    # Static: the inbound module never imports the classifier or an intent module, and back.
    for mod, banned in (
        ("services/safety/inbound.py", ("services.safety.classifier", "services.intent")),
        ("services/safety/classifier.py", ("services.safety.inbound", "services.intent")),
    ):
        tree = ast.parse((REPO / mod).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(banned), (mod, node.module)


def test_h19_c4_classifier_outage_escalates(kit) -> None:
    """H19-C4: chat endpoint unavailable -> free text is never auto-handled: it goes to staff
    ("AI check unavailable" alert, hand-off with the emergency-numbers safety net; owner decision
    2026-12-04); the inbound check fails closed to a human handoff; the rules still run."""
    from services.models.client import InMemoryRecorder
    from services.models.shared import CHAT, EndpointMonitor, SharedModelClient, capabilities
    from services.safety import classifier, inbound
    from services.safety.provenance import PatientText
    from services.safety.redflag.engine import Route

    def down(url: str, timeout: float) -> dict:
        raise ConnectionError("refused")

    monitor = EndpointMonitor(fetch=down)  # chat, embed, rerank: all unreachable
    monitor.check_all()
    rec = InMemoryRecorder()
    client = SharedModelClient(CHAT, monitor, rec)
    caps = capabilities(monitor)
    assert not caps.redflag_classifier and caps.redflag_rules and caps.human_transfer

    ctx = kit.turn("chat")
    out = kit.escalation.process_turn_union(
        PatientText("can I book for Monday"), ctx, classifier.RedFlagClassifier(client)
    )
    assert out.route == Route.NURSE_REVIEW and not out.auto_handle_allowed
    assert kit.store.rows[-1][1].source == "uncertainty"
    assert kit.store.rows[-1][1].reason_codes == ("classifier.unavailable",)
    assert out.alerts == ["ai_check_unavailable:front_desk"]
    assert out.patient_messages[0].allowed and "1122" in out.patient_messages[0].text
    # The rules still act on their own during the outage.
    ctx2 = kit.turn("chat")
    out2 = kit.escalation.process_turn_union(
        PatientText("crushing chest pain"), ctx2, classifier.RedFlagClassifier(client)
    )
    assert out2.route == Route.EMERGENCY and kit.store.rows[-1][1].source == "rules"
    # Inbound check: unavailable -> not allowed to continue, human handoff.
    io = inbound.InboundSafetyService(
        inbound.InboundSafetyCheck(client), kit.sender, kit.alerts, kit.audit
    ).handle(PatientText("can I book for Monday"), kit.turn("web"))
    assert not io.proceed and io.action == "handoff"
    # Every fast-fail is still recorded (rule 4), and nothing was sent to the endpoint.
    assert rec.rows and {r.outcome for r in rec.rows} == {"endpoint_unavailable"}


@pytest.mark.skip(reason="implemented in Phase 17")
def test_h19_c6_approval_guard_language_bias_measured() -> None:
    """H19-C6: the approval prompt (guard B, `safety-classifier-30b-approval-v1`) is measured on
    matched Urdu (script and Devanagari TTS) and English safe/unsafe template examples; a
    confirmed Urdu bias is fixed by a new prompt version (new guard_models row), never by an
    override. Until then H03-C9 is the only route for a B false positive (ADR 0018 §8)."""
