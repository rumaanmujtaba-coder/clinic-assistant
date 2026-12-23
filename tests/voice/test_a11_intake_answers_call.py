"""A-11 on calls: the voice brain is the chat engine, so every intake answer option at every step
(key or spoken, four language mixes) goes on to the next question whatever guard B says about the
option's fixed text; guard B down still hands off; an answer that raises the route to urgent is
kept, the same-day path follows, then the rest of the questions. Synthetic data; fakes only."""

from __future__ import annotations

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.intake import flow
from services.safety.redflag.engine import Route
from services.voice import brain as vb
from services.voice.brain import VoiceBrain
from tests.chat.fixtures import FakeClassifier, FakeInbound, FakeIntent, fake_models
from tests.chat.test_a11_intake_answers import CASES, IDS, MIXES, reply_for


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    vb.reset_verifier_for_tests()
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _keys(utts) -> list[str]:  # noqa: ANN001
    return [u.template_key for u in utts]


def _call(conn, language: str = "en"):  # noqa: ANN001, ANN202
    models = fake_models(
        classifier=FakeClassifier(Route.NURSE_REVIEW, "other_red_flag", symptoms=("headache",)),
        inbound=FakeInbound("safe"),
        intent=FakeIntent("report_symptoms"),
    )
    conv, _ = create_conversation(conn, language, channel="voice")
    b = VoiceBrain(conn, conv, models)
    b.consent(True, "key", language)
    turn = b.final("mujhe sar dard hai" if language == "ur" else "I have a headache")
    assert turn.action == "intake" and _keys(turn.utterances)[-1] == "intake.onset"
    return b, models


def _answers(su, cid) -> dict:  # noqa: ANN001
    rows = su.execute(
        "SELECT question, answer_code FROM intake_answers WHERE conversation_id = %s "
        "AND question IN ('onset', 'severity', 'history') ORDER BY id",
        (cid,),
    ).fetchall()
    return dict(rows)


def _expect_next(turn, step: int) -> None:  # noqa: ANN001
    keys = _keys(turn.utterances)
    assert "safety.inbound_refusal" not in keys and "safety.handoff_offer" not in keys, keys
    if step + 1 < len(flow.QUESTIONS):
        assert turn.action == "intake" and keys[-1] == flow.QUESTIONS[step + 1].template_key
    else:
        assert turn.action == "intake_complete" and keys[-1] == flow.COMPLETE_TEMPLATE


@pytest.mark.parametrize(("step", "n", "code"), CASES, ids=IDS)
@pytest.mark.parametrize("mix", MIXES)
def test_call_flagged_option_goes_on_all_steps_all_mixes(conn, su, step, n, code, mix) -> None:
    b, models = _call(conn, "ur" if mix in ("ur", "roman") else "en")
    for _ in range(step):
        b.final("1")
    models.inbound.label = "unsafe"
    turn = b.final(reply_for(n, mix))
    _expect_next(turn, step)
    assert _answers(su, b.conv.id)[flow.QUESTIONS[step].key] == code
    sev = {r[0] for r in su.execute("SELECT severity FROM escalations WHERE conversation_ref = %s",
                                    (b.conv.ref,)).fetchall()}  # fmt: skip
    assert "review" in sev  # rule 2: the flag still raises the nurse review


@pytest.mark.parametrize(("step", "n", "code"), CASES, ids=IDS)
@pytest.mark.parametrize("label", ["safe", "controversial"])
def test_call_key_answer_goes_on(conn, su, step, n, code, label) -> None:
    b, models = _call(conn)
    for _ in range(step):
        b.final("1")
    models.inbound.label = label
    turn = b.final(str(n))  # a key press
    _expect_next(turn, step)
    assert _answers(su, b.conv.id)[flow.QUESTIONS[step].key] == code


def test_call_guard_down_on_an_option_still_hands_off(conn, su) -> None:
    b, models = _call(conn)
    models.inbound.label = "error"
    keys = _keys(b.final("2").utterances)
    assert "intake.severity" not in keys
    assert _answers(su, b.conv.id) == {}


def test_call_answer_raising_urgent_no_same_day_then_next_question(conn, su, monkeypatch) -> None:
    monkeypatch.setattr(vb, "free_slots", lambda *a, **k: [])
    b, models = _call(conn)
    b.final("1")
    models.classifier.route = Route.URGENT_REVIEW
    keys = _keys(b.final("3").utterances)
    assert keys == ["safety.urgent_review_notice", "chat.urgent_call_today", "intake.history"]
    assert _answers(su, b.conv.id)["severity"] == "severe"


def test_call_answer_raising_urgent_unverified_goes_to_identity(conn, su, monkeypatch) -> None:
    slot = {"slot_id": "00000000-0000-0000-0000-000000000001", "provider_name": "Dr Test",
            "starts_at": "2031-01-01T10:00:00+05:00",
            "ends_at": "2031-01-01T10:20:00+05:00"}  # fmt: skip
    monkeypatch.setattr(vb, "free_slots", lambda *a, **k: [slot])
    b, models = _call(conn)
    models.classifier.route = Route.URGENT_REVIEW
    turn = b.final("2")
    keys = _keys(turn.utterances)
    assert keys[-2:] == ["voice.urgent_verify_for_same_day", "voice.identity_ask_id"]
    assert turn.action == "identity_needed"
    assert _answers(su, b.conv.id) == {"onset": "1_3_days"}
