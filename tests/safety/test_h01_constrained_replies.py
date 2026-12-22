"""H01-C9 (owner decision B, Phase 8, ADR 0024 §2): constrained replies.

A reply that EXACTLY equals an option the assistant just offered is handled like a button press
(no guard B, no intent model), but the red-flag rules still run on it; anything else takes the
full pipeline. NEVER weaken this test to make something pass (CLAUDE.md rule 7)."""

from __future__ import annotations

import pytest

from services.safety.escalation import EscalationService
from tests.chat.fixtures import FakeInbound, FakeIntent, fake_models
from tests.chat.test_chat_api import _say, _start

pytestmark = pytest.mark.safety

FREE_TEXTS = [
    "1 and I have crushing chest pain",
    "1 سینے میں درد",
    "1 seene mein dard",
    "severe chest pain",
    "1\n2",
    "11",
    "one",
    "1 " + "x" * 30,
    "I can't breathe",
]


def _onset_offered(api):  # noqa: ANN001, ANN202
    inbound = FakeInbound()
    models = fake_models(inbound=inbound, intent=FakeIntent("report_symptoms"))
    _body, h = _start(api, models)
    out = _say(api, h, "I have had a sore throat")
    assert out["action"] == "intake"
    return inbound, models, h


@pytest.mark.parametrize("text", FREE_TEXTS)
def test_h01_c9_free_text_never_skips_the_pipeline(api, chat_templates, text) -> None:
    inbound, models, h = _onset_offered(api)
    n_guard, n_intent, n_clf = inbound.calls, models.intent.calls, models.classifier.calls
    _say(api, h, text)
    assert inbound.calls == n_guard + 1, "guard B must judge free text"
    assert models.classifier.calls == n_clf + 1, "the classifier must see free text"
    assert models.intent.calls == n_intent + 1


def test_h01_c9_rules_still_run_on_constrained_replies(api, chat_templates, monkeypatch) -> None:
    inbound, models, h = _onset_offered(api)
    seen: list[str] = []
    real = EscalationService.process_turn

    def spy(self, text, ctx, *, partial=False):  # noqa: ANN001, ANN202
        seen.append(text.raw)
        return real(self, text, ctx, partial=partial)

    monkeypatch.setattr(EscalationService, "process_turn", spy)
    n_guard = inbound.calls
    out = _say(api, h, "1")
    # owner decision 2026-12-22 (ADR 0031 §6): guard B sees the option's fixed text (+1)
    assert out["action"] == "intake" and inbound.calls == n_guard + 1  # button-equivalent
    assert seen == ["1"], "the red-flag rules run on every constrained reply"


def test_h01_c9_no_offer_no_shortcut(api, chat_templates) -> None:
    inbound = FakeInbound()
    models = fake_models(inbound=inbound, intent=FakeIntent("other"))
    _body, h = _start(api, models)
    for text in ("1", "2", "123456", "severe"):
        n = inbound.calls
        _say(api, h, text)
        assert inbound.calls == n + 1
