"""ADR 0040 on calls: "Did you mean Dr X?" is spoken only to a VERIFIED caller (owner decision
2026-12-24), then yes / no / key; references to the times read out; a model-only "yes" never
books. The 30B is a fake client. Synthetic data only."""

from __future__ import annotations

import pytest

from services.chat import nlu
from services.chat.engine import create_conversation
from services.voice.brain import VoiceBrain
from tests.chat.fixtures import fake_models
from tests.chat.test_adr0040_nlu import FakeLLM, khattak, listed  # noqa: F401
from tests.frontdesk.fixtures import otp_for
from tests.voice.test_u_owner_call_findings import _booked, _keys, conn  # noqa: F401


def _call(conn, llm, lang: str):  # noqa: ANN001, ANN202, F811
    conv, _ = create_conversation(conn, lang, channel="voice")
    b = VoiceBrain(conn, conv, fake_models(intent=nlu.NluClassifier(llm, channel="voice")))
    b.consent(True, "key", lang)
    return b


def _identify(b, su, patient, pending, lang: str):  # noqa: ANN001, ANN202
    _pid, _mrn, phone, dob = patient
    assert b.identity_check(phone.lstrip("+"), dob, lang)[0] == "challenge_issued"
    status, utts = b.identity_code(otp_for(su, phone), pending, lang)
    assert status == "verified"
    return utts


def _to_doubt(conn, su, world, lang: str):  # noqa: ANN001, ANN202, F811
    llm = FakeLLM(intent="book_appointment", doctor=listed("Dr Zubaida Khattak"))
    b = _call(conn, llm, lang)
    turn = b.final("book me with doctor zebra cut tack")
    assert "voice.clarify_doctor" not in _keys(turn)  # nobody is named before identity
    assert "Khattak" not in " ".join(u.text for u in turn.utterances)
    if turn.pending is None:  # the kind of doctor / day is asked first
        pytest.fail(f"unexpected turn {turn.action} {_keys(turn)}")
    return b, llm, _identify(b, su, world.patients[0], turn.pending, lang)


@pytest.mark.parametrize("lang", ["en", "ur"])
@pytest.mark.parametrize("answer", ["1", "yes", "2", "no"])
def test_did_you_mean_after_identity(conn, su, world, khattak, lang, answer) -> None:  # noqa: ANN001, F811
    b, _llm, utts = _to_doubt(conn, su, world, lang)
    assert _keys(utts)[-1] == "voice.clarify_doctor" and "Khattak" in utts[-1].text
    said = {"yes": "جی ہاں", "no": "نہیں"}.get(answer, answer) if lang == "ur" else answer
    turn = b.final(said)
    assert "voice.clarify_doctor" not in _keys(turn)
    slots = [u for u in turn.utterances if u.template_key.startswith("voice.slot_choice")]
    if answer in ("1", "yes"):
        assert slots and all("Khattak" in u.text for u in slots)
    else:
        assert b._memory.get("provider_id") is None


def test_until_the_template_is_approved_times_are_offered_without_a_doctor(
        conn, su, world, khattak, monkeypatch) -> None:  # noqa: ANN001, F811  # fmt: skip
    monkeypatch.setattr(VoiceBrain, "_send_clarify_doctor", lambda *a, **k: False)
    b, _llm, utts = _to_doubt(conn, su, world, "en")
    assert "voice.clarify_doctor" not in _keys(utts) and b._memory.get("provider_id") is None


@pytest.mark.parametrize(("lang", "said"), [("en", "the second one"), ("ur", "دوسرا والا")])
def test_a_time_by_reference_is_read_back_and_only_a_parsed_yes_books(
        conn, su, world, khattak, lang, said) -> None:  # noqa: ANN001, F811  # fmt: skip
    llm = FakeLLM(intent="book_appointment")
    b = _call(conn, llm, lang)
    turn = b.final("book with Dr Zubaida Khattak")
    utts = _identify(b, su, world.patients[1], turn.pending, lang)
    assert "voice.slot_choice_2" in _keys(utts)
    second = next(u.text for u in utts if u.template_key == "voice.slot_choice_2")
    llm.will(intent="choose_option", option="O2")
    turn = b.final(said)
    assert _keys(turn) == ["voice.booking_confirm"]
    assert "Khattak" in turn.utterances[0].text and "Khattak" in second
    llm.will(intent="confirm")
    turn = b.final("make it so")  # only the model hears a yes
    assert turn.action == "nlu_reask_yes_no" and _booked(su, world.patients[1][0]) == 0
    assert b.final("1").action == "booked" and _booked(su, world.patients[1][0]) == 1


def test_understanding_down_the_keys_still_book(conn, su, world, khattak) -> None:  # noqa: ANN001, F811
    llm = FakeLLM(intent="book_appointment")
    b = _call(conn, llm, "en")
    turn = b.final("book with Dr Zubaida Khattak")
    _identify(b, su, world.patients[2], turn.pending, "en")
    llm.fail = TimeoutError("read timeout")
    assert _keys(b.final("1")) == ["voice.booking_confirm"]
    assert b.final("1").action == "booked"


@pytest.mark.parametrize("lang", ["en", "ur"])
def test_star_menu_works_with_every_model_down(conn, su, lang) -> None:  # noqa: ANN001, F811
    """E-5: the * key needs no model; it is stored as the caller's key and audited."""
    conv, _ = create_conversation(conn, lang, channel="voice")
    b = VoiceBrain(conn, conv, None)
    b.consent(True, "key", lang)
    utts = b.menu_replay(lang)
    assert _keys(utts) == ["voice.menu"] and utts[0].language == lang
    row = su.execute("SELECT body_text, input_method FROM chat_messages WHERE conversation_id = "
                     "%s AND role = 'patient'", (conv.id,)).fetchall()  # fmt: skip
    assert row == [("*", "key")]


def test_abuse_warning_not_approved_goes_to_staff(conn, monkeypatch) -> None:  # noqa: ANN001, F811
    """Guard B refused voice.abuse_warning: until it is approved, the approved staff hand-off."""
    from services.safety.gate import GateDecision  # noqa: PLC0415

    b = _call(conn, FakeLLM(intent="abusive"), "en")
    real = b.send
    no = GateDecision(False, "test")
    monkeypatch.setattr(
        b, "send", lambda key, *a, **k: no if "abuse" in key else real(key, *a, **k)
    )
    turn = b.final("you are useless")
    assert turn.action == "abuse_handoff" and _keys(turn)
