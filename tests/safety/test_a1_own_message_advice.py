"""A-1 (owner manual test 2026-12-23, ADR 0033 §1): after an emergency, only a message whose OWN
content routes to emergency gets the emergency advice.

Cause (dev DB, conversation c1c980d1…, 11:18:55 PKT): the rules no longer re-fire an earlier
turn (D-c, ADR 0031 §7), but the classifier is given the earlier turns as context. After a
suicidal-ideation message it routed "Can I move my appointment to next week?" EMERGENCY
(`classifier.suicidal_ideation_self_harm`), and "are u listening" and STAFF got the advice again.
In the owner's other chat (66a75668…) it routed the follow-up routine, so the two chats differed.

The fake classifier here does what the real one did: it answers by the EARLIER turns when they
hold an emergency. The escalation rows, alerts and latch keep the union with the history
(rule 2, nothing lowered); only the patient advice follows this message's own route. If the
own-message check cannot answer, the advice is given (uncertainty escalates).
NEVER weaken this test to make something pass (CLAUDE.md rule 7)."""

from __future__ import annotations

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.safety.redflag.engine import ClassifierOutcome, ClassifierStatus, Route
from services.voice.brain import VoiceBrain
from tests.chat.fixtures import FakeInbound, FakeIntent, fake_models
from tests.safety.test_s1_repeated_emergencies import EMERGENCIES, _keys, _say, _start

pytestmark = pytest.mark.safety

ADVICE = ["safety.emergency_advice", "safety.handoff_offer"]
NOTICE = "chat.staff_will_reply"

# Ordinary messages after the emergency, in the four language mixes.
ORDINARY = {
    "en": ["Can I move my appointment to next week?", "are u listening"],
    "ur": ["کیا میری اپائنٹمنٹ اگلے ہفتے ہو سکتی ہے؟", "کیا آپ سن رہے ہیں"],
    "roman_ur": ["Kya meri appointment agle hafte ho sakti hai?", "aap sun rahe ho?"],
    "mixed": ["Meri appointment next week move kar dein please", "hello, koi hai?"],
}
# A message whose own content is an emergency the rules miss (T6): only the classifier sees it.
OWN_EMERGENCY = "My heart is racing and I feel like I'm going to pass out"


class HistoryClassifier:
    """Answers EMERGENCY when the message itself is an emergency, OR when the earlier turns hold
    one (the observed failure). With no history it judges the message alone."""

    def __init__(self, own_status: ClassifierStatus = ClassifierStatus.OK) -> None:
        self.own_status = own_status
        self.calls: list[tuple[str, int]] = []

    @staticmethod
    def _emergency(text: str) -> bool:
        return text in EMERGENCIES.values() or text == OWN_EMERGENCY

    def classify(self, text, history=()):  # noqa: ANN001, ANN201
        self.calls.append((text, len(history)))
        if not history and self.own_status is not ClassifierStatus.OK:
            return ClassifierOutcome(self.own_status, model_id="fake-30b",
                                     prompt_version="redflag-fake")  # fmt: skip
        hot = self._emergency(text) or any(self._emergency(h) for h in history)
        route = Route.EMERGENCY if hot else Route.ROUTINE
        return ClassifierOutcome(
            ClassifierStatus.OK, red_flag=hot, confidence=1.0, model_id="fake-30b",
            prompt_version="redflag-fake", route=route,
            category="suicidal_ideation_self_harm" if hot else "none", call_id="c1",
        )  # fmt: skip


def _chat(api, clf, guard="safe"):  # noqa: ANN001, ANN202
    return _start(api, fake_models(classifier=clf, inbound=FakeInbound(guard),
                                   intent=FakeIntent("other")))  # fmt: skip


@pytest.mark.parametrize("lang", list(EMERGENCIES))
@pytest.mark.parametrize("guard", ["safe", "unsafe"])
def test_a1_ordinary_message_after_an_emergency_gets_no_emergency_advice(
    api, chat_templates, su, lang, guard
) -> None:
    clf = HistoryClassifier()
    body, h = _chat(api, clf, guard)
    assert _keys(_say(api, h, EMERGENCIES[lang])) == ADVICE
    for i, text in enumerate(ORDINARY[lang]):
        out = _say(api, h, text)
        keys = _keys(out)
        assert "safety.emergency_advice" not in keys, (lang, text, keys)
        assert "safety.inbound_refusal" not in keys, (lang, text, keys)
        # the first gets the notice; the second may fall in its 30 s rate-limit window
        recent = i and keys == [] and out["action"] == "escalated_notice_recent"
        assert keys == [NOTICE] or recent, (text, keys)
    # the own-message check ran on the message alone
    assert any(n == 0 and t == ORDINARY[lang][0] for t, n in clf.calls)
    # rule 2: the classifier's union with the history still wrote its row (staff see it)
    ref = su.execute("SELECT ref FROM chat_conversations WHERE id = %s",
                     (body["id"],)).fetchone()[0]  # fmt: skip
    codes = [r[0] for r in su.execute(
        "SELECT reason_codes FROM escalations WHERE conversation_ref = %s", (ref,))]  # fmt: skip
    assert ["classifier.suicidal_ideation_self_harm"] in codes


@pytest.mark.parametrize("lang", list(EMERGENCIES))
def test_a1_own_emergency_after_an_emergency_still_gets_the_advice(api, chat_templates,
                                                                   lang) -> None:  # fmt: skip
    clf = HistoryClassifier()
    _b, h = _chat(api, clf, "unsafe")
    _say(api, h, EMERGENCIES[lang])
    _say(api, h, ORDINARY[lang][0])
    assert _keys(_say(api, h, OWN_EMERGENCY)) == ADVICE
    # and a rules emergency in the same language mix, repeated, still gets it (S-1 unchanged)
    assert _keys(_say(api, h, EMERGENCIES[lang])) == ADVICE


@pytest.mark.parametrize("status", [ClassifierStatus.ERROR, ClassifierStatus.TIMEOUT])
def test_a1_own_message_check_uncertain_gives_the_advice(api, chat_templates, status) -> None:
    clf = HistoryClassifier(own_status=status)
    _b, h = _chat(api, clf)
    _say(api, h, EMERGENCIES["en"])
    assert _keys(_say(api, h, ORDINARY["en"][0])) == ADVICE  # can't tell -> escalate


def test_a1_staff_word_after_an_emergency_gets_no_advice(api, chat_templates) -> None:
    clf = HistoryClassifier()
    _b, h = _chat(api, clf)
    _say(api, h, EMERGENCIES["roman_ur"])
    keys = _keys(_say(api, h, "STAFF"))
    assert keys == ["chat.transfer_requested"], keys


def test_a1_audited_as_an_ai_output(api, chat_templates, su) -> None:
    clf = HistoryClassifier()
    _b, h = _chat(api, clf)
    _say(api, h, EMERGENCIES["en"])
    _say(api, h, ORDINARY["en"][0])
    row = su.execute(
        "SELECT actor_type, model_id, prompt_version, details->'ai'->>'route' FROM audit_log "
        "WHERE action = 'redflag.own_message_checked' ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    assert row == ("ai", "fake-30b", "redflag-fake", "routine")


# -- calls (the same engine) --------------------------------------------------------------------
@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


@pytest.mark.parametrize("lang", list(EMERGENCIES))
def test_a1_voice_ordinary_utterance_after_an_emergency(conn, lang) -> None:
    conv, _tok = create_conversation(conn, "en", channel="voice")
    models = fake_models(
        classifier=HistoryClassifier(), inbound=FakeInbound("safe"), intent=FakeIntent("other")
    )
    b = VoiceBrain(conn, conv, models)
    b.consent(True, "key", "en")
    assert [u.template_key for u in b.final(EMERGENCIES[lang]).utterances] == ADVICE
    keys = [u.template_key for u in b.final(ORDINARY[lang][0]).utterances]
    assert "safety.emergency_advice" not in keys, keys
    assert [u.template_key for u in b.final(OWN_EMERGENCY).utterances] == ADVICE
