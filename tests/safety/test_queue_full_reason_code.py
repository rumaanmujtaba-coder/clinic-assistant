"""Capacity hand-offs get their own reason code; behaviour unchanged (owner 2026-12-08, ADR 0028).

A client-queue rejection (`QueueFull`, incl. eviction by a safety call) used to be recorded as
`classifier.error`, `intent.unavailable` and guard B `call_failed`. It is now `queue_full` in all
four paths. These tests prove the code changed and NOTHING else did: the classifier still
escalates exactly like any other fault (rule 2: uncertainty escalates), intent still hands off,
guard B still fails closed (`error`), and a queue TIMEOUT keeps its timeout code.
NEVER weaken these tests to make something pass (CLAUDE.md rule 7).
"""

from __future__ import annotations

import pytest

from services.admin.metrics import handoff_reason
from services.chat.intent import IntentClassifier
from services.models.client import ModelUnavailable
from services.models.limiter import QueueFull, QueueTimeout, is_queue_full
from services.safety.classifier import RedFlagClassifier, UnionRedFlag
from services.safety.inbound import InboundSafetyCheck
from services.safety.outbound_guard import OutboundGuardB
from services.safety.redflag.engine import ClassifierStatus, Route

pytestmark = pytest.mark.safety


def _queue_full() -> ModelUnavailable:
    """Exactly what SharedModelClient raises on a limiter rejection (services/models/shared.py)."""
    try:
        try:
            raise QueueFull("client queue full (8)")
        except QueueFull as inner:
            raise ModelUnavailable("qwen-chat: queue_full (client queue full (8))") from inner
    except ModelUnavailable as exc:
        return exc


def _queue_timeout() -> ModelUnavailable:
    try:
        try:
            raise QueueTimeout("no slot within 0.50 s")
        except QueueTimeout as inner:
            raise ModelUnavailable("qwen-chat: queue_timeout (no slot within 0.50 s)") from inner
    except ModelUnavailable as exc:
        return exc


class Raising:
    def __init__(self, exc: BaseException) -> None:
        self.exc = exc

    def chat(self, *_a, **_kw):  # noqa: ANN002, ANN003
        raise self.exc


BENIGN = "can I book a check-up next week"
RED = "my father has crushing chest pain and is sweating"


def test_is_queue_full_detects_the_chained_limiter_rejection() -> None:
    assert is_queue_full(_queue_full())
    assert is_queue_full(QueueFull("evicted by a safety call (client queue full)"))
    assert not is_queue_full(_queue_timeout())
    assert not is_queue_full(RuntimeError("boom"))
    assert not is_queue_full(ModelUnavailable("qwen-chat: endpoint unavailable (down)"))


@pytest.mark.parametrize("text", [BENIGN, RED])
def test_classifier_queue_full_code_and_same_escalation_as_error(text) -> None:
    full = UnionRedFlag(RedFlagClassifier(Raising(_queue_full()))).assess(text)
    err = UnionRedFlag(RedFlagClassifier(Raising(RuntimeError("boom")))).assess(text)
    assert full.classifier.status is ClassifierStatus.QUEUE_FULL
    assert full.reason_codes == ["classifier.queue_full"]
    assert err.reason_codes == ["classifier.error"]
    # behaviour unchanged: same route, same source, never routine
    assert full.route == err.route
    assert full.route >= Route.NURSE_REVIEW
    assert full.source == err.source
    assert full.rules.route == err.rules.route


def test_classifier_queue_timeout_keeps_timeout_code() -> None:
    out = UnionRedFlag(RedFlagClassifier(Raising(_queue_timeout()))).assess(BENIGN)
    assert out.reason_codes == ["classifier.timeout"]
    assert out.route >= Route.NURSE_REVIEW


def test_intent_queue_full_code_still_not_ok() -> None:
    out = IntentClassifier(Raising(_queue_full())).classify(BENIGN)
    assert out.status == "queue_full"
    assert out.status != "ok"  # the engine hands off on any status but ok (unchanged)
    assert IntentClassifier(Raising(RuntimeError("boom"))).classify(BENIGN).status == "error"


def test_inbound_guard_b_queue_full_still_fails_closed() -> None:
    v = InboundSafetyCheck(Raising(_queue_full())).check(BENIGN)
    assert (v.label, v.reason) == ("error", "queue_full")
    v2 = InboundSafetyCheck(Raising(RuntimeError("boom"))).check(BENIGN)
    assert (v2.label, v2.reason) == ("error", "call_failed")


def test_outbound_guard_b_queue_full_still_fails_closed() -> None:
    g = OutboundGuardB(Raising(_queue_full()))
    assert (g.verdict(BENIGN).label, g.verdict(BENIGN).reason) == ("error", "queue_full")
    assert g.check(BENIGN) == "error"  # RuntimeGuard protocol: blocks


def test_admin_metrics_count_the_new_codes_as_queue_full() -> None:
    assert handoff_reason(["classifier.queue_full"]) == "queue_full"
    assert handoff_reason(["intent.queue_full"]) == "queue_full"
    assert handoff_reason(["inbound.error", "inbound.queue_full"]) == "queue_full"
    assert handoff_reason(["classifier.error"]) == "error"
    assert handoff_reason(["classifier.timeout"]) == "timeout"
