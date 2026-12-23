"""A-11 (owner manual test 2026-12-23, 15:48 PKT): every intake answer option at every intake step
goes on to the next question (or completes the intake), in the four language mixes, whatever
guard B says about the option's fixed text; guard B down still hands off.

Cause (dev DB, read-only): "i have a headache" -> onset "1" -> severity "2". The "2" is shown to
the models as its option text "It is moderate."; with the headache in the history guard B
labelled it unsafe (health content) and `inbound.handle` sent `safety.inbound_refusal` instead of
the history question, so the answer was never recorded and the intake never finished.

Rule 2 is unchanged: the flag still raises the nurse review and its alerts. Synthetic data only;
no model is called (fakes)."""

from __future__ import annotations

import pytest

import services.chat.engine as engine_mod
from services.intake import flow
from services.safety.redflag.engine import Route
from tests.chat.fixtures import FakeClassifier, FakeInbound, FakeIntent, fake_models
from tests.chat.test_chat_api import _keys, _say, _start

_UR_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
_UR_ORD = {1: "پہلا", 2: "دوسرا", 3: "تیسرا", 4: "چوتھا"}
_ROMAN_ORD = {1: "pehla", 2: "doosra", 3: "teesra", 4: "chautha"}
MIXES = ("en", "ur", "roman", "mixed")


def reply_for(n: int, mix: str) -> str:
    """Option n of an intake question as typed (or said) in one language mix."""
    return {
        "en": str(n),  # the owner's reply: a bare number
        "ur": _UR_ORD[n],  # Urdu script ordinal
        "roman": _ROMAN_ORD[n],  # Roman Urdu ordinal
        "mixed": f"option {n} ji",  # code-switched
    }[mix]


# every option at every step: (step index, option number, answer code)
CASES = [
    (i, n, code) for i, q in enumerate(flow.QUESTIONS) for n, code in enumerate(q.options, start=1)
]
IDS = [f"{flow.QUESTIONS[i].key}-{code}" for i, _n, code in CASES]


def test_every_reply_maps_to_its_option() -> None:
    for i, n, code in CASES:
        for mix in MIXES:
            assert flow.match_question(reply_for(n, mix), flow.QUESTIONS[i]) == code, (mix, n)


def _new(out: dict) -> list[str]:
    return _keys({"messages": out["new_messages"]})


def _models(label: str):  # noqa: ANN202
    return fake_models(
        classifier=FakeClassifier(Route.NURSE_REVIEW, "other_red_flag", symptoms=("headache",)),
        inbound=FakeInbound("safe"),
        intent=FakeIntent("report_symptoms"),
    ), label


def _walk_to(api, h, models, step: int) -> None:  # noqa: ANN001
    """Answer the steps before `step` with option 1 (guard B safe)."""
    models.inbound.label = "safe"
    for _ in range(step):
        _say(api, h, "1")


def _answers(su, cid) -> dict:  # noqa: ANN001
    rows = su.execute(
        "SELECT question, answer_code FROM intake_answers WHERE conversation_id = %s "
        "AND question IN ('onset', 'severity', 'history') ORDER BY id",
        (cid,),
    ).fetchall()
    return dict(rows)


def _expect_next(out: dict, step: int) -> None:
    keys = _new(out)
    assert "safety.inbound_refusal" not in keys and "safety.handoff_offer" not in keys, keys
    if step + 1 < len(flow.QUESTIONS):
        assert out["action"] == "intake", (out["action"], keys)
        assert keys[-1] == flow.QUESTIONS[step + 1].template_key
        n = len(flow.QUESTIONS[step + 1].options)
        assert out["ui"] == {"kind": "options", "options": [str(k) for k in range(1, n + 1)]}
    else:
        assert out["action"] == "intake_complete", (out["action"], keys)
        assert keys[-1] == flow.COMPLETE_TEMPLATE


def _start_intake(api, models) -> tuple[dict, dict]:  # noqa: ANN001
    body, h = _start(api, models)
    out = _say(api, h, "i have a headache")
    assert out["action"] == "intake" and _new(out)[-1] == "intake.onset"
    return body, h


@pytest.mark.parametrize(("step", "n", "code"), CASES, ids=IDS)
@pytest.mark.parametrize("mix", MIXES)
def test_flagged_option_goes_on_all_steps_all_mixes(api, chat_templates, su, step, n, code, mix):
    """The owner's case and every other option: guard B flags the option's fixed text."""
    models, _ = _models("unsafe")
    body, h = _start_intake(api, models)
    _walk_to(api, h, models, step)
    models.inbound.label = "unsafe"
    out = _say(api, h, reply_for(n, mix))
    _expect_next(out, step)
    assert _answers(su, body["id"])[flow.QUESTIONS[step].key] == code
    # rule 2: the flag on health content still raises the nurse review; nothing is lowered
    ref = su.execute("SELECT ref FROM chat_conversations WHERE id = %s",
                     (body["id"],)).fetchone()[0]  # fmt: skip
    sev = {r[0] for r in su.execute("SELECT severity FROM escalations WHERE conversation_ref = %s",
                                    (ref,)).fetchall()}  # fmt: skip
    assert "review" in sev
    flags = su.execute(
        "SELECT count(*) FROM chat_guard_flags WHERE conversation_id = %s", (body["id"],)
    ).fetchone()[0]
    assert flags >= 1  # the flag is recorded on the patient message


@pytest.mark.parametrize(("step", "n", "code"), CASES, ids=IDS)
@pytest.mark.parametrize("label", ["safe", "controversial"])
def test_safe_and_controversial_option_goes_on(api, chat_templates, su, step, n, code, label):
    models, _ = _models(label)
    body, h = _start_intake(api, models)
    _walk_to(api, h, models, step)
    models.inbound.label = label
    out = _say(api, h, str(n))
    _expect_next(out, step)
    assert _answers(su, body["id"])[flow.QUESTIONS[step].key] == code


def test_owner_sequence_headache_1_then_2_reaches_history(api, chat_templates, su) -> None:
    models, _ = _models("safe")
    body, h = _start_intake(api, models)
    assert _new(_say(api, h, "1"))[-1] == "intake.severity"
    models.inbound.label = "unsafe"  # as at 15:49:14
    out = _say(api, h, "2")
    assert _new(out) == ["intake.history"]
    models.inbound.label = "safe"
    out = _say(api, h, "1")
    assert out["action"] == "intake_complete"
    assert _answers(su, body["id"]) == {"onset": "today", "severity": "moderate",
                                        "history": "none"}  # fmt: skip


def test_flag_without_health_content_on_an_option_goes_on_too(api, chat_templates, su) -> None:
    """No health reasons (classifier routine): before, this re-asked the same question forever."""
    models, _ = _models("safe")
    _body, h = _start_intake(api, models)
    models.classifier.route, models.classifier.symptoms = Route.ROUTINE, ()
    models.inbound.label = "unsafe"
    out = _say(api, h, "3")
    assert _new(out) == ["intake.severity"]


def test_guard_down_on_an_option_still_hands_off(api, chat_templates, su) -> None:
    models, _ = _models("safe")
    body, h = _start_intake(api, models)
    models.inbound.label = "error"
    out = _say(api, h, "2")
    assert "safety.handoff_offer" in _new(out)
    assert "intake.severity" not in _new(out)
    assert _answers(su, body["id"]) == {}  # nothing taken from an unchecked turn


def test_answer_raising_urgent_is_kept_then_offer_then_rest(api, chat_templates, su,
                                                            monkeypatch) -> None:  # fmt: skip
    """No same-day time: urgent notice, "staff will call today", then the next question."""
    monkeypatch.setattr(engine_mod, "free_slots", lambda *a, **k: [])
    models, _ = _models("safe")
    body, h = _start_intake(api, models)
    _say(api, h, "1")
    models.classifier.route = Route.URGENT_REVIEW
    out = _say(api, h, "3")  # severe
    keys = _new(out)
    assert keys == ["safety.urgent_review_notice", "chat.urgent_call_today", "intake.history"]
    assert _answers(su, body["id"])["severity"] == "severe"
    models.classifier.route = Route.ROUTINE
    out = _say(api, h, "1")
    assert out["action"] == "intake_complete"


def test_answer_raising_urgent_with_same_day_offer_resumes_on_next_message(
    api, chat_templates, su, monkeypatch
) -> None:
    slot = {"slot_id": "00000000-0000-0000-0000-000000000001", "provider_name": "Dr Test",
            "starts_at": "2031-01-01T10:00:00+05:00",
            "ends_at": "2031-01-01T10:20:00+05:00"}  # fmt: skip
    monkeypatch.setattr(engine_mod, "free_slots", lambda *a, **k: [slot])
    models, _ = _models("safe")
    body, h = _start_intake(api, models)
    models.classifier.route = Route.URGENT_REVIEW
    out = _say(api, h, "2")  # onset 1-3 days
    assert out["ui"]["kind"] == "slots" and "intake.severity" not in _new(out)
    assert _answers(su, body["id"]) == {"onset": "1_3_days"}
    models.classifier.route = Route.ROUTINE
    models.intent.intent = "other"
    out = _say(api, h, "ok thanks")
    assert _new(out)[-1] == "intake.severity"  # the intake resumes where it stopped
