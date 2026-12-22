"""H01-C9 extended (owner follow-up 2026-12-07, ADR 0024 §2.1): widened constrained replies.

A FIXED list of acknowledgement and option-selection variants (English, Urdu script, Roman Urdu,
code-switched) counts as a button press only when it maps unambiguously to an offered option.
Anything else, including any variant with extra words, symptoms, durations or negation, takes the
full pipeline (rules ∪ classifier, guard B, intent). NEVER weaken this test to make something
pass (CLAUDE.md rule 7)."""

from __future__ import annotations

import pytest

from services.intake import flow
from tests.chat.fixtures import FakeInbound, FakeIntent, fake_models
from tests.chat.test_chat_api import _say, _start

pytestmark = pytest.mark.safety

# Free text that LOOKS like a choice. None of it may skip guard B / classifier / intent.
FREE_TEXTS = [
    "haan dard hai",
    "haan seene mein dard",
    "ہاں سینے میں درد ہے",
    "ji bukhar hai",
    "doosra wala nahi",
    "pehla dard",
    "option 2 but my chest hurts",
    "2 din se bukhar",
    "do din se",
    "do",
    "ek",
    "one",
    "two",
    "no 2",
    "theek nahi hai",
    "ٹھیک نہیں ہے",
    "haan mujhe saans nahi aa rahi",
    "ok but I fainted",
    "yes I can't breathe",
    "2 tablets",
    "3 baje",
    "option 2 aur dawai batao",
    "doosra wala, aur dose?",
    "haan\nseene mein dard",
    "ji " + "x" * 30,
]


def test_free_texts_are_not_in_the_closed_set() -> None:
    for t in FREE_TEXTS:
        assert flow.match_choice(t, 4) is None, t
        for q in flow.QUESTIONS:
            assert flow.match_question(t, q) is None, (t, q.key)


def _onset_offered(api):  # noqa: ANN001, ANN202
    inbound = FakeInbound()
    models = fake_models(inbound=inbound, intent=FakeIntent("report_symptoms"))
    _body, h = _start(api, models)
    assert _say(api, h, "I have had a sore throat")["action"] == "intake"
    return inbound, models, h


@pytest.mark.parametrize("text", FREE_TEXTS)
def test_free_text_never_skips_the_pipeline(api, chat_templates, text) -> None:
    inbound, models, h = _onset_offered(api)
    n = (inbound.calls, models.classifier.calls, models.intent.calls)
    _say(api, h, text)
    assert (inbound.calls, models.classifier.calls, models.intent.calls) == (
        n[0] + 1, n[1] + 1, n[2] + 1)  # fmt: skip


@pytest.mark.parametrize("text", ["doosra wala", "option 2", "دوسرا", "2 number", "दूसरा"])
def test_choice_is_a_button_press_but_rules_still_run(api, chat_templates, monkeypatch, text):
    from services.safety.escalation import EscalationService

    inbound, models, h = _onset_offered(api)
    seen: list[str] = []
    real = EscalationService.process_turn

    def spy(self, t, ctx, *, partial=False):  # noqa: ANN001, ANN202
        seen.append(t.raw)
        return real(self, t, ctx, partial=partial)

    monkeypatch.setattr(EscalationService, "process_turn", spy)
    n = (inbound.calls, models.intent.calls)
    out = _say(api, h, text)
    # owner decision 2026-12-22 (ADR 0031 §6): guard B sees the option's fixed text (+1)
    assert out["action"] == "intake" and (inbound.calls, models.intent.calls) == (n[0] + 1, n[1])
    assert seen == [text], "the red-flag rules run on every constrained reply"


def test_acknowledgement_with_several_options_is_free_text(api, chat_templates) -> None:
    inbound, models, h = _onset_offered(api)  # four onset options: "haan" is ambiguous
    n = inbound.calls
    _say(api, h, "haan")
    assert inbound.calls == n + 1


# -- "nahi" (owner instruction 2026-12-07): an approved answer ONLY where it was offered ---------
NAHI_FREE = ["seene mein dard nahi ja raha", "saans nahi aa rahi", "nahi, dard barh gaya",
             "nahi pata", "سانس نہیں آ رہی"]  # fmt: skip


def _spy_rules(monkeypatch) -> list[str]:  # noqa: ANN001
    from services.safety.escalation import EscalationService

    seen: list[str] = []
    real = EscalationService.process_turn

    def spy(self, t, ctx, *, partial=False):  # noqa: ANN001, ANN202
        seen.append(t.raw)
        return real(self, t, ctx, partial=partial)

    monkeypatch.setattr(EscalationService, "process_turn", spy)
    return seen


def test_nahi_matches_only_the_question_that_offers_it() -> None:
    assert flow.match_question("nahi", flow.HISTORY) == "none"
    assert flow.match_question("nahi", flow.ONSET) is None
    assert flow.match_question("nahi", flow.SEVERITY) is None
    assert flow.match_choice("nahi", 1) is None and flow.match_choice("nahi", 4) is None
    for t in NAHI_FREE:
        assert flow.match_choice(t, 4) is None, t
        for q in flow.QUESTIONS:
            assert flow.match_question(t, q) is None, (t, q.key)


def _history_offered(api):  # noqa: ANN001, ANN202
    inbound, models, h = _onset_offered(api)
    assert _say(api, h, "1")["action"] == "intake"  # onset -> severity
    assert _say(api, h, "1")["action"] == "intake"  # severity -> history (offers "nahi")
    return inbound, models, h


def test_nahi_is_a_button_press_only_when_history_is_pending(api, chat_templates, monkeypatch):
    inbound, models, h = _history_offered(api)
    seen = _spy_rules(monkeypatch)
    n = (inbound.calls, models.intent.calls)
    out = _say(api, h, "nahi")
    # owner decision 2026-12-22 (ADR 0031 §6): guard B sees the option's fixed text (+1)
    assert out["action"] == "intake_complete" and (inbound.calls, models.intent.calls) == (
        n[0] + 1, n[1])  # fmt: skip
    assert seen == ["nahi"], "the red-flag rules run on every constrained reply"


def test_nahi_with_another_question_pending_takes_the_full_pipeline(api, chat_templates):
    inbound, models, h = _onset_offered(api)  # onset offers numbers / today only
    n = (inbound.calls, models.classifier.calls, models.intent.calls)
    _say(api, h, "nahi")
    assert (inbound.calls, models.classifier.calls, models.intent.calls) == (
        n[0] + 1, n[1] + 1, n[2] + 1)  # fmt: skip


def test_nahi_with_nothing_pending_takes_the_full_pipeline(api, chat_templates):
    inbound = FakeInbound()
    models = fake_models(inbound=inbound, intent=FakeIntent("other"))
    _body, h = _start(api, models)
    n = (inbound.calls, models.classifier.calls)
    _say(api, h, "nahi")
    assert (inbound.calls, models.classifier.calls) == (n[0] + 1, n[1] + 1)


@pytest.mark.parametrize("text", NAHI_FREE)
def test_longer_nahi_text_never_matches_and_gets_the_rules(api, chat_templates, monkeypatch,
                                                           text):  # fmt: skip
    inbound, models, h = _history_offered(api)  # even where "nahi" IS an offered answer
    seen = _spy_rules(monkeypatch)
    n = (inbound.calls, models.classifier.calls, models.intent.calls)
    _say(api, h, text)
    assert (inbound.calls, models.classifier.calls, models.intent.calls) == (
        n[0] + 1, n[1] + 1, n[2] + 1)  # fmt: skip
    assert seen == [text], "the red-flag rules run on every message"
