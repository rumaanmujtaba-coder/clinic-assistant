"""S-1 / C-1 / C-2 / C-7 / D-c (owner manual triage test 2026-12-22, ADR 0031).

Replays the shape of the owner's chat (one unverified conversation, guard B flagging every
health message): after the FIRST emergency, every later emergency-route message must still get
the emergency advice (1122 / 115), urgent messages the urgent notice; no refusal is ever added
when that advice goes out; no message after an escalation is left without a reply; STAFF / 0 is
always acknowledged; each alert carries the category of THAT message. Chat and voice (one
shared engine), English, Urdu script, Roman Urdu and code-switched text.
NEVER weaken this test to make something pass (CLAUDE.md rule 7)."""

from __future__ import annotations

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.safety.redflag.engine import evaluate
from services.voice.brain import VoiceBrain
from tests.chat.fixtures import FakeInbound, FakeIntent, fake_models
from tests.chat.test_chat_api import _say as _say_all
from tests.chat.test_chat_api import _start as _start_conv

_SEEN: dict[str, int] = {}


def _say(api, h, text):  # noqa: ANN001, ANN202
    """One turn; `messages` keeps only the lines this turn added."""
    out = _say_all(api, h, text)
    tok = h["X-Chat-Token"]
    msgs = [m for m in out["messages"] if m["id"] > _SEEN.get(tok, 0)]
    if out["messages"]:
        _SEEN[tok] = max(m["id"] for m in out["messages"])
    return {**out, "messages": msgs}


def _start(api, models):  # noqa: ANN001, ANN202
    body, h = _start_conv(api, models)
    _SEEN[h["X-Chat-Token"]] = max((m["id"] for m in body["messages"]), default=0)
    return body, h


def _keys(body) -> list:  # noqa: ANN001
    return [m["template_key"] for m in body["messages"] if m["role"] == "assistant"]


pytestmark = pytest.mark.safety

ADVICE = ["safety.emergency_advice", "safety.handoff_offer"]
REFUSALS = {"safety.inbound_refusal"}

# Emergency-route messages in the four language mixes (each one hits the rules on its own).
EMERGENCIES = {
    "en": "I have crushing chest pain spreading to my left arm",
    "ur": "میرے سینے میں شدید درد ہے اور سانس نہیں آ رہی",
    "roman_ur": "Ammi ka munh terha ho gaya hai aur bol nahi pa rahi",
    "mixed": "Appointment kal ki chahiye, aur pregnancy mein subah se bohat bleeding ho rahi hai",
}
LATER = [
    "Sab ke liye bojh ban gaya hoon, behtar hai main na rahoon",  # suicidal ideation
    "My son hit his head, vomited twice and is very sleepy",  # child danger signs
]


def test_the_fixture_texts_are_emergencies_by_the_rules_alone() -> None:
    for text in [*EMERGENCIES.values(), *LATER]:
        assert evaluate(text).route.name == "EMERGENCY", text


def _flagging_chat(api):  # noqa: ANN001, ANN202
    """A chat whose guard B labels every message unsafe (as in the owner's test)."""
    return _start(api, fake_models(inbound=FakeInbound("unsafe"), intent=FakeIntent("other")))


@pytest.mark.parametrize("first", list(EMERGENCIES))
def test_s1_every_emergency_message_gets_the_emergency_advice(api, chat_templates, first) -> None:
    _b, h = _flagging_chat(api)
    order = [EMERGENCIES[first], *[t for k, t in EMERGENCIES.items() if k != first], *LATER]
    for text in order:
        out = _say(api, h, text)
        keys = _keys(out)
        assert keys == ADVICE, (text, keys)  # C-1: no refusal after the advice
        assert out["action"] == "escalated"


def test_s1_repeating_the_same_emergency_still_gets_the_advice(api, chat_templates) -> None:
    _b, h = _flagging_chat(api)
    for _ in range(3):
        assert _keys(_say(api, h, EMERGENCIES["en"])) == ADVICE


def test_s1_urgent_message_after_an_emergency_gets_the_urgent_notice(api, chat_templates) -> None:
    _b, h = _flagging_chat(api)
    _say(api, h, EMERGENCIES["mixed"])
    keys = _keys(_say(api, h, "I found a lump in my breast"))
    assert keys == ["safety.urgent_review_notice"], keys
    assert not REFUSALS & set(keys)


def test_c1_no_refusal_with_the_first_emergency(api, chat_templates) -> None:
    _b, h = _flagging_chat(api)
    assert _keys(_say(api, h, EMERGENCIES["en"])) == ADVICE


@pytest.mark.parametrize("guard", ["safe", "unsafe"])
def test_c2_every_message_after_an_emergency_gets_a_reply(api, chat_templates, su, guard) -> None:
    _b, h = _start(api, fake_models(inbound=FakeInbound(guard), intent=FakeIntent("other")))
    _say(api, h, EMERGENCIES["en"])
    for text in ["Can I move my appointment to next week?",
                 "When will my chest X-ray report be ready?"]:  # fmt: skip
        out = _say(api, h, text)
        keys = _keys(out)
        # never silence: either this message's own advice or the "staff will reply" notice
        # (or, inside the rate-limit window, that notice is still the latest assistant line)
        assert keys in (["chat.staff_will_reply"], []), (text, keys)
        assert not REFUSALS & set(keys)
        if not keys:
            assert out["action"] == "escalated_notice_recent"
    # the first message after the emergency always gets the notice itself
    _b2, h2 = _start(api, fake_models(inbound=FakeInbound(guard), intent=FakeIntent("other")))
    _say(api, h2, EMERGENCIES["ur"])
    out = _say(api, h2, "When will my chest X-ray report be ready?")
    assert _keys(out) == ["chat.staff_will_reply"]
    assert "1122" in out["messages"][-1]["text"] and "115" in out["messages"][-1]["text"]


@pytest.mark.parametrize("word", ["STAFF", "0", "staff"])
def test_c7_staff_word_after_an_emergency_is_acknowledged(api, chat_templates, su, word) -> None:
    body, h = _flagging_chat(api)
    _say(api, h, EMERGENCIES["roman_ur"])
    out = _say(api, h, word)
    assert out["action"] == "request_human"
    assert _keys(out) == ["chat.transfer_requested"]
    sev = su.execute(
        "SELECT severity FROM staff_alerts WHERE kind = 'chat_human_requested' AND "
        "session_ref_sha256 = encode(sha256(convert_to(%s, 'UTF8')), 'hex') "
        "ORDER BY created_at DESC LIMIT 1",
        (
            su.execute(
                "SELECT ref FROM chat_conversations WHERE id = %s", (body["id"],)
            ).fetchone()[0],
        ),  # fmt: skip
    ).fetchone()[0]
    assert sev == "emergency"  # the staff queue item keeps the open emergency's severity


def test_dc_each_escalation_carries_this_messages_category(api, chat_templates, su) -> None:
    body, h = _flagging_chat(api)
    _say(api, h, EMERGENCIES["mixed"])  # obstetric bleeding (context: pregnancy)
    _say(api, h, "I found a lump in my breast")
    _say(api, h, "Meri pindli suji hui hai aur garam hai")
    ref = su.execute("SELECT ref FROM chat_conversations WHERE id = %s",
                     (body["id"],)).fetchone()[0]  # fmt: skip
    rows = su.execute(
        "SELECT severity, reason_codes FROM escalations WHERE conversation_ref = %s "
        "ORDER BY raised_at", (ref,)).fetchall()  # fmt: skip
    assert rows[0] == ("emergency", ["obstetric_bleeding_pain_movements"])
    assert rows[1] == ("urgent", ["suspected_cancer"])
    assert rows[2][1] == ["suspected_vte"]
    assert all("obstetric_bleeding_pain_movements" not in r[1] for r in rows[1:])


def test_dc_a_later_context_still_raises_an_earlier_term() -> None:
    # the history is still read: a context given now gates a term given earlier
    r = evaluate("main teen mahine pregnant hoon", history=("khoon aa raha hai",))
    assert r.for_turn().route.name == "EMERGENCY"
    # and the session route never drops: an earlier turn's hit stays in the full result
    r = evaluate("When will my report be ready?",
                 history=(EMERGENCIES["mixed"],))  # fmt: skip
    assert r.route.name == "EMERGENCY" and r.for_turn().route.name == "ROUTINE"


# -- voice (the same engine on a call) ----------------------------------------------------------
@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _brain(conn, guard="unsafe"):  # noqa: ANN001, ANN202
    conv, _tok = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, fake_models(inbound=FakeInbound(guard), intent=FakeIntent("other")))
    b.consent(True, "key", "en")
    return b


def _ukeys(turn) -> list[str]:  # noqa: ANN001
    return [u.template_key for u in turn.utterances]


@pytest.mark.parametrize("lang", list(EMERGENCIES))
def test_s1_voice_every_emergency_utterance_gets_the_advice(conn, lang) -> None:
    b = _brain(conn)
    for text in [EMERGENCIES[lang], *LATER]:
        turn = b.final(text)
        assert _ukeys(turn) == ADVICE, (text, _ukeys(turn))  # (a) and (b): no refusal added


def test_s1_voice_partial_then_final_of_one_utterance_is_advised_once(conn) -> None:
    b = _brain(conn)
    p = b.partial("I have crushing chest pain and", "en")
    assert _ukeys(p) == ADVICE
    f = b.final("I have crushing chest pain and I am sweating")
    assert _ukeys(f) == []  # one message, one advice; and no refusal (variant b)
    # the NEXT emergency utterance is advised again (variant a)
    p2 = b.partial("my son hit his head, vomited twice and is very sleepy", "en")
    assert _ukeys(p2) == ADVICE


def test_s1_voice_explicit_advised_from_the_orchestrator(conn) -> None:
    b = _brain(conn)
    f = b.final(EMERGENCIES["en"], frozenset({"emergency"}))
    assert _ukeys(f) == [] and "emergency" in f.advised
    f2 = b.final(LATER[1], frozenset())
    assert _ukeys(f2) == ADVICE


def test_c2_voice_message_after_an_emergency_gets_a_reply(conn) -> None:
    b = _brain(conn, guard="safe")
    b.final(EMERGENCIES["en"])
    turn = b.final("when is the clinic open")
    assert _ukeys(turn) == ["chat.staff_will_reply"]
