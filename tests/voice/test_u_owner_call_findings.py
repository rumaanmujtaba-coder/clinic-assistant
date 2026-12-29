"""Owner call test 2026-12-24, U-1 to U-6 (ADR 0038 §6-11), at state-machine level, English and
Urdu, by voice and by key; the chat side of U-1 through the chat API.

U-1 choosing which appointment (list of up to 3, "next", pick by number / key / voice, read back,
confirm; the only one: read back at once); U-2 the menu once per call ("Anything else?", * and
"repeat" replay it, silence gets "Are you still there?"); U-3 end of turn (longer silence while
digits are given, never a turn ended in a digit sequence); U-4 any key stops playback (never a
protected message); U-5 short re-asks; U-6 a day / doctor said earlier is used. Synthetic data;
fake models; no audio, GPU or model.
"""

from __future__ import annotations

import asyncio
import datetime as dt

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.frontdesk.scheduling import Actor, Scheduler
from services.voice import audio_config
from services.voice import brain as vb
from services.voice.brain import VoiceBrain, VoiceTurn
from services.voice.orchestrator import State, _incomplete
from tests.chat.fixtures import FakeIntent, fake_models
from tests.chat.test_chat_api import _start
from tests.frontdesk.fixtures import otp_for
from tests.voice.test_call_fixes import Brain as FixBrain
from tests.voice.test_call_fixes import _call, _until
from tests.voice.test_orchestrator import U

LIST3 = ["voice.appt_choice_1", "voice.appt_choice_2", "voice.appt_choice_3", "voice.appt_choose"]
WORDS = {
    ("en", "voice"): {"next": "next", "second": "the second one", "yes": "yes", "no": "no"},
    ("ur", "voice"): {"next": "agla", "second": "doosra wala", "yes": "ji haan", "no": "nahi"},
    ("en", "key"): {"next": "9", "second": "2", "yes": "1", "no": "2"},
    ("ur", "key"): {"next": "9", "second": "۲", "yes": "1", "no": "2"},
}
CASES = list(WORDS)


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    vb.reset_verifier_for_tests()
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _keys(turn) -> list[str]:  # noqa: ANN001
    utts = turn.utterances if isinstance(turn, VoiceTurn) else turn
    return [u.template_key for u in utts]


def _book(conn, world, patient: int, slots: list[int]) -> list[str]:  # noqa: ANN001
    pid = world.patients[patient][0]
    return [str(Scheduler(conn).book(pid, world.slots[i], via="front_desk",
                                     actor=Actor("system", "test"))[0]) for i in slots]  # fmt: skip


def _booked(su, pid) -> int:  # noqa: ANN001
    return su.execute("SELECT count(*) FROM appointments WHERE patient_id = %s AND "
                      "status = 'booked'", (pid,)).fetchone()[0]  # fmt: skip


def _verified_call(conn, su, world, patient: int, lang: str, intent: str):  # noqa: ANN001, ANN202
    conv, _ = create_conversation(conn, lang, channel="voice")
    b = VoiceBrain(conn, conv, fake_models(intent=FakeIntent(intent)))
    b.consent(True, "key", lang)
    turn = b.final("my appointment")
    assert _keys(turn) == ["voice.identity_ask_id"] and turn.pending == ("appointments", {})
    _pid, _mrn, phone, dob = world.patients[patient]
    assert b.identity_check(phone.lstrip("+"), dob, lang)[0] == "challenge_issued"
    status, utts = b.identity_code(otp_for(su, phone), turn.pending, lang)
    assert status == "verified"
    return b, utts


# -- U-1: which appointment, by call ------------------------------------------------------------
@pytest.mark.parametrize(("lang", "mode"), CASES)
def test_u1_call_lists_all_appointments_three_at_a_time_then_cancels_the_chosen_one(
    conn,
    su,
    world,
    lang,
    mode,  # noqa: ANN001
) -> None:
    w = WORDS[(lang, mode)]
    ids = _book(conn, world, 0, [0, 1, 2, 3])
    b, utts = _verified_call(conn, su, world, 0, lang, "cancel_appointment")
    assert _keys(utts) == ["voice.identity_verified", *LIST3]
    said = " ".join(u.text for u in utts)
    assert "Dr Test Provider" in said  # administrative fields only (H12-C3), from the rows
    t = b.final(w["next"])  # the 4th
    assert _keys(t) == ["voice.appt_choice_1", "voice.appt_choose"]
    t = b.final("1")
    assert _keys(t) == ["voice.cancel_confirm"]  # cancel was asked for: read back, confirm
    t = b.final(w["no"])  # not this one: nothing cancelled
    assert _booked(su, world.patients[0][0]) == 4
    t = b.final("cancel my appointment")
    assert _keys(t) == LIST3
    t = b.final(w["second"])
    assert _keys(t) == ["voice.cancel_confirm"]
    t = b.final(w["yes"])
    assert _keys(t) == ["voice.appointment_cancelled"] and t.action == "cancelled"
    left = {r[0] for r in su.execute("SELECT id::text FROM appointments WHERE patient_id = %s "
                                     "AND status = 'booked'", (world.patients[0][0],))}  # fmt: skip
    assert left == {ids[0], ids[2], ids[3]}  # the SECOND one (soonest first) was cancelled


@pytest.mark.parametrize(("lang", "mode"), CASES)
def test_u1_call_change_reads_back_then_moves_the_chosen_appointment(conn, su, world, lang,
                                                                     mode) -> None:  # noqa: ANN001  # fmt: skip
    w = WORDS[(lang, mode)]
    ids = _book(conn, world, 1, [0, 1])
    b, utts = _verified_call(conn, su, world, 1, lang, "reschedule_appointment")
    assert _keys(utts) == ["voice.identity_verified", "voice.appt_choice_1", "voice.appt_choice_2",
                           "voice.appt_choose"]  # fmt: skip
    t = b.final(w["second"])
    assert _keys(t) == ["voice.change_confirm"]
    t = b.final(w["yes"])
    assert _keys(t)[-1] == "voice.slots_choose"  # free times to move it to
    t = b.final("1")
    assert _keys(t) == ["voice.booking_confirm"]
    t = b.final(w["yes"])
    assert t.action == "rescheduled"
    st = dict(su.execute("SELECT id::text, status FROM appointments WHERE id = ANY(%s::uuid[])",
                         (ids,)).fetchall())  # fmt: skip
    assert st == {ids[0]: "booked", ids[1]: "cancelled"}  # the chosen (second) one moved


@pytest.mark.parametrize(("lang", "intent", "key"), [
    ("en", "cancel_appointment", "voice.cancel_confirm"),
    ("ur", "cancel_appointment", "voice.cancel_confirm"),
    ("en", "reschedule_appointment", "voice.change_confirm"),
    ("ur", "reschedule_appointment", "voice.change_confirm"),
])  # fmt: skip
def test_u1_call_only_one_appointment_goes_straight_to_the_action_read_back(
    conn,
    su,
    world,
    lang,
    intent,
    key,  # noqa: ANN001
) -> None:
    """Owner 2026-12-24 (ADR 0038 §6): no list and no "1 change, 2 cancel" step; the read-back
    and the confirmation stay."""
    _book(conn, world, 2, [0])
    b, utts = _verified_call(conn, su, world, 2, lang, intent)
    assert _keys(utts) == ["voice.identity_verified", key]
    assert _keys(b.final("no" if lang == "en" else "nahi"))  # declined: nothing done
    assert _booked(su, world.patients[2][0]) == 1


def test_u1_call_key_2_with_one_appointment_reads_it_with_change_or_cancel(conn, su,
                                                                           world) -> None:  # noqa: ANN001  # fmt: skip
    _book(conn, world, 2, [0])
    b, _utts = _verified_call(conn, su, world, 2, "en", "cancel_appointment")
    b.final("no")
    assert _keys(b.final("2")) == ["voice.appointment_next"]  # no action said


def test_u1_call_no_appointment(conn, su, world) -> None:  # noqa: ANN001
    _b, utts = _verified_call(conn, su, world, 3, "ur", "cancel_appointment")
    assert _keys(utts) == ["voice.identity_verified", "voice.no_appointment"]


def test_u1_unverified_caller_cannot_pick_from_a_forged_list(conn, world) -> None:  # noqa: ANN001
    conv, _ = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, fake_models(intent=FakeIntent("other")))
    b.consent(True, "key", "en")
    b._offer("appt_list", {"ids": [str(world.slots[0])], "action": "cancel", "offset": 0,
                           "more": False})  # fmt: skip
    t = b.final("1")
    assert _keys(t) == ["voice.identity_ask_id"]  # never acts unverified


# -- U-1: the same in chat ---------------------------------------------------------------------
def _chat_verified(api, su, world, patient: int, lang: str, intent: str):  # noqa: ANN001, ANN202
    from tests.frontdesk.test_api import _verify

    _body, h = _start(api, fake_models(intent=FakeIntent(intent)), language=lang)
    tok = _verify(api, su, world.patients[patient])
    r = api.post("/chat/conversations/current/verified", headers={**h, "X-Patient-Session": tok})
    assert r.status_code == 200, r.text
    return {**h, "X-Patient-Session": tok}


def _ask(api, h, text):  # noqa: ANN001, ANN202
    r = api.post("/chat/conversations/current/messages", json={"text": text}, headers=h)
    assert r.status_code == 200, r.text
    out = r.json()
    return out, [m["template_key"] for m in out["new_messages"] if m["role"] == "assistant"]


@pytest.mark.parametrize("lang", ["en", "ur"])
def test_u1_chat_which_appointment_with_buttons_then_cancel(api, chat_templates, su, world,
                                                            conn, lang) -> None:  # noqa: ANN001  # fmt: skip
    ids = _book(conn, world, 0, [0, 1, 2, 3])
    h = _chat_verified(api, su, world, 0, lang, "cancel_appointment")
    out, keys = _ask(api, h, "cancel my appointment")
    assert keys == ["chat.appointment_choose"]
    assert out["ui"]["kind"] == "appointments" and out["ui"]["more"] is True
    assert [a["appointment_id"] for a in out["ui"]["appointments"]] == ids[:3]
    assert all(a["provider_name"] == "Dr Test Provider" for a in out["ui"]["appointments"])
    out, keys = _ask(api, h, "next" if lang == "en" else "اگلا")
    assert [a["appointment_id"] for a in out["ui"]["appointments"]] == ids[3:]
    out, keys = _ask(api, h, "1")
    assert keys == ["chat.cancel_confirm"] and out["ui"]["options"] == ["1", "2"]
    assert out["ui"]["appointment"]["appointment_id"] == ids[3]  # the card shows which one
    text = out["new_messages"][-1]["text"]
    assert "Dr Test Provider" not in text  # the read-back text carries no patient details
    out, keys = _ask(api, h, "1")
    assert keys == ["chat.appointment_cancelled"] and out["action"] == "cancelled"
    assert _booked(su, world.patients[0][0]) == 3


@pytest.mark.parametrize("lang", ["en", "ur"])
def test_u1_chat_change_moves_the_chosen_appointment(api, chat_templates, su, world, conn,
                                                     lang) -> None:  # noqa: ANN001  # fmt: skip
    ids = _book(conn, world, 1, [0, 1])
    h = _chat_verified(api, su, world, 1, lang, "reschedule_appointment")
    out, keys = _ask(api, h, "change my appointment")
    assert keys == ["chat.appointment_choose"] and len(out["ui"]["appointments"]) == 2
    out, keys = _ask(api, h, "2")
    assert keys == ["chat.change_confirm"] and out["ui"]["appointment"]["appointment_id"] == ids[1]
    out, keys = _ask(api, h, "1")
    assert keys == ["chat.slots_offered"] and out["ui"]["reschedule_of"] == ids[1]
    slot = out["ui"]["slots"][0]
    assert slot["reschedule_of"] == ids[1]
    r = api.post("/chat/conversations/current/book",
                 json={"slot_id": slot["slot_id"], "reschedule_of": slot["reschedule_of"]},
                 headers=h)  # fmt: skip
    assert r.status_code == 200, r.text
    st = dict(su.execute("SELECT id::text, status FROM appointments WHERE id = ANY(%s::uuid[])",
                         (ids,)).fetchall())  # fmt: skip
    assert st == {ids[0]: "booked", ids[1]: "cancelled"}


@pytest.mark.parametrize(("lang", "intent", "key"), [
    ("en", "cancel_appointment", "chat.cancel_confirm"),
    ("ur", "reschedule_appointment", "chat.change_confirm"),
])  # fmt: skip
def test_u1_chat_only_one_appointment_goes_straight_to_the_action_read_back(
    api,
    chat_templates,
    su,
    world,
    conn,
    lang,
    intent,
    key,  # noqa: ANN001
) -> None:
    """Owner 2026-12-24 (ADR 0038 §6): no list; the read-back with its card and 1/2 stay."""
    ids = _book(conn, world, 2, [0])
    h = _chat_verified(api, su, world, 2, lang, intent)
    out, keys = _ask(api, h, "my appointment")
    assert keys == [key] and out["ui"]["options"] == ["1", "2"]
    assert out["ui"]["appointment"]["appointment_id"] == ids[0]
    _out, _keys2 = _ask(api, h, "2")  # no: nothing done
    assert _booked(su, world.patients[2][0]) == 1


def test_u1_chat_cannot_move_another_patients_appointment(api, chat_templates, su, world,
                                                          conn) -> None:  # noqa: ANN001  # fmt: skip
    other = _book(conn, world, 2, [4])
    h = _chat_verified(api, su, world, 3, "en", "reschedule_appointment")
    body = {"slot_id": str(world.slots[5]), "reschedule_of": other[0]}
    r = api.post("/chat/conversations/current/book", json=body, headers=h)
    assert r.status_code == 409  # "not found" for another patient's appointment
    assert _booked(su, world.patients[2][0]) == 1


# -- U-2: the menu once per call ---------------------------------------------------------------
REPEATS = [("en", "repeat"), ("en", "*"), ("en", "options"),
           ("ur", "dobara"), ("ur", "دوبارہ"), ("ur", "*")]  # fmt: skip


@pytest.mark.parametrize(("lang", "repeat"), REPEATS)
def test_u2_menu_once_then_anything_else_and_only_star_or_repeat_replays_it(conn, lang,
                                                                            repeat) -> None:  # noqa: ANN001  # fmt: skip
    conv, _ = create_conversation(conn, lang, channel="voice")
    b = VoiceBrain(conn, conv, fake_models(intent=FakeIntent("other")))
    assert _keys(b.consent(True, "key", lang)) == ["voice.menu"]  # once, after consent
    assert _keys(b.final("hmm")) == ["voice.not_understood"]  # never the whole menu again
    assert _keys(b.anything_else(lang)) == ["voice.anything_else"]
    t = b.final(repeat)
    assert _keys(t) == ["voice.menu"] and t.action == "menu_repeat"
    assert conn.execute("SELECT count(*) FROM voice_call_events WHERE conversation_id = %s "
                        "AND kind = 'menu_repeat'", (conv.id,)).fetchone()[0] == 1  # fmt: skip


@pytest.mark.parametrize("lang", ["en", "ur"])
def test_u2_still_there_keeps_the_question_on_the_line(conn, su, world, lang) -> None:  # noqa: ANN001
    _book(conn, world, 0, [0, 1])
    b, utts = _verified_call(conn, su, world, 0, lang, "cancel_appointment")
    assert _keys(utts)[-1] == "voice.appt_choose"
    assert _keys(b.still_there(lang)) == ["voice.still_there"]
    assert _keys(b.final("2")) == ["voice.cancel_confirm"]  # still answers "which one?"


def test_u2_orchestrator_silence_asks_are_you_still_there_and_done_task_asks_anything_else() -> (
    None
):
    class B(FixBrain):
        def still_there(self, language):  # noqa: ANN001, ANN201
            self._log("still_there")
            return [U("voice.still_there", language)]

        def anything_else(self, language):  # noqa: ANN001, ANN201
            self._log("anything_else")
            return [U("voice.anything_else", language)]

    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        o.brain = o.rules_brain = brain2
        await o.on_key("1")
        await _until(lambda: not o.playing)
        brain2.final_reply = ["booking.appointment_confirmed"]
        await o.on_asr({"type": "final", "text": "yes please book it"})
        await _until(lambda: "voice.anything_else" in speaker.started)
        assert speaker.started.count("voice.menu") == 1  # the menu only after consent
        await _until(lambda: ("still_there",) in brain2.calls, 2.0)  # silence: not the menu
        assert ("repeat",) not in brain2.calls

    brain2 = B()
    _call(run)


# -- U-3: end of turn ---------------------------------------------------------------------------
def test_u3_values_and_digits_profile_per_language() -> None:
    en, ur = audio_config.DEFAULTS["en"], audio_config.DEFAULTS["ur"]
    assert (en.vad.silence_ms, ur.vad.silence_ms) == (800, 900)
    assert (en.digits_profile().silence_ms, ur.digits_profile().silence_ms) == (1200, 1300)
    assert en.digits_profile().threshold == en.vad.threshold  # only the silence changes


@pytest.mark.parametrize(("text", "mid"), [
    ("my number is 0300", True), ("zero three double one", True), ("fourteen march", True),
    ("at 10", True), ("I want to cancel", False), ("ek do teen", True), ("پندرہ مارچ", True),
    ("میری تاریخ پیدائش انیس سو", True), ("شکریہ", False),
])  # fmt: skip
def test_u3_turn_ending_in_a_number_is_detected(text, mid) -> None:  # noqa: ANN001
    assert audio_config.ends_mid_number(text) is mid


def test_u3_incomplete_identity_answers() -> None:
    assert _incomplete("id", "zero three zero zero", "0300")  # a mobile number being read out
    assert _incomplete("id", "nine two three", None)
    assert not _incomplete("id", "03001234567", "03001234567")
    assert not _incomplete("id", "000101", "000101")  # an MRN
    assert _incomplete("code", "four eight two", "482")
    assert not _incomplete("code", "482913", "482913")
    assert _incomplete("dob", "fourteen march", None)
    assert not _incomplete("dob", "14 March 1985", dt.date(1985, 3, 14))


@pytest.mark.parametrize("lang", ["en", "ur"])
def test_u3_orchestrator_uses_the_digits_profile_and_never_ends_a_digit_sequence(lang) -> None:  # noqa: ANN001
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1" if lang == "en" else "2")
        await _until(lambda: not o.playing)
        await asyncio.sleep(0.6)  # past the barge tail: the caller's profile
        ctl = o.asr_ctl  # type: ignore[attr-defined]
        want = audio_config.DEFAULTS[lang]
        await o.on_asr({"type": "partial", "text": "my number is zero three"})
        await _until(lambda: ctl and ctl[-1].get("silence_ms") == want.digits_silence_ms)
        await o.on_asr({"type": "final", "text": "I want to cancel"})
        await _until(lambda: ctl[-1].get("silence_ms") == want.vad.silence_ms)
        # an identity step: the digits profile while it is open; a short answer is held
        brain.pending = ("appointments", {})
        await o.on_asr({"type": "final", "text": "cancel my appointment"})
        await _until(lambda: o.ident is not None)
        await _until(lambda: ctl[-1].get("silence_ms") == want.digits_silence_ms)
        await o.on_asr({"type": "final", "text": "zero three zero zero"})
        await _until(lambda: o._digit_hold is not None)
        assert not any(c[0] == "heard" for c in brain.calls)  # not used yet
        await o.on_asr({"type": "final", "text": "one two three four five six seven"})
        await _until(lambda: any(c[0] == "check" for c in brain.calls) or o.ident["step"] == "dob")
        assert o.ident["id"] == "03001234567"  # joined, one answer

    _call(run, reprompt_s=5.0)  # no silence re-prompt during the test


def _short_hold(o) -> None:  # noqa: ANN001
    import dataclasses

    o.audio = {k: dataclasses.replace(v, digit_hold_ms=600) for k, v in o.audio.items()}


def test_u3_a_held_answer_is_used_after_the_hold() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        _short_hold(o)
        await o.on_key("1")
        await _until(lambda: not o.playing)
        brain.pending = ("appointments", {})
        await o.on_asr({"type": "final", "text": "cancel my appointment"})
        await _until(lambda: o.ident is not None)
        await o.on_asr({"type": "final", "text": "zero three zero zero one"})
        await _until(lambda: o._digit_hold is not None)
        await _until(lambda: o.ident["step"] == "dob", 4.0)  # used as it is after the hold
        assert o.ident["id"] == "03001"

    _call(run)


# -- U-4: a key stops playback ------------------------------------------------------------------
def test_u4_keyboard_key_or_space_stops_playback_but_never_a_protected_message() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await _until(lambda: not o.playing)
        o.say([U("voice.menu")])
        await _until(lambda: o.playing)
        await o.on_interrupt("space")
        assert not o.playing and {"type": "stop"} in client.events
        assert ("event", "key_interrupt") in [c[:2] for c in brain.calls]
        o.say([U("safety.emergency_advice")])
        await _until(lambda: o.playing)
        await o.on_interrupt("keyboard")
        assert o.playing and o.current.template_key == "safety.emergency_advice"

    _call(run, chunks=40, chunk_s=0.02)


def test_u4_interrupt_never_cuts_the_opening_until_it_was_heard() -> None:
    """ADR 0041 (owner 2026-12-29): the first sentence is never cut; after it a key stops us, and
    stopping is not consent."""

    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _until(lambda: o.playing)
        assert o.state is State.CONSENT
        o._disclosure_heard = False
        await o.on_interrupt("keyboard")
        assert o.playing
        o._disclosure_heard = True
        await o.on_interrupt("keyboard")
        assert not o.playing and o.state is State.CONSENT and not o.consented

    _call(run, chunks=40, chunk_s=0.02)


def test_u4_barge_values_between_v6_and_the_earlier_ones() -> None:
    for lang, (lo, hi) in {"en": (400, 600), "ur": (400, 700)}.items():
        b = audio_config.DEFAULTS[lang].barge
        assert lo < b.min_speech_ms < hi and 0.8 < b.threshold < 0.85
        assert -35.0 < b.min_rms_dbfs < -32.0
        assert 0 < audio_config.DEFAULTS[lang].barge_grace_ms < 1000


# -- U-5: short re-asks -------------------------------------------------------------------------
@pytest.mark.parametrize("lang", ["en", "ur"])
def test_u5_reasks_are_short_and_keep_the_question(conn, su, world, lang) -> None:  # noqa: ANN001
    _book(conn, world, 1, [0, 1])
    b, _utts = _verified_call(conn, su, world, 1, lang, "cancel_appointment")
    t = b.final("7")  # a key that fits no option: the short re-ask, not the list again
    assert _keys(t) == ["voice.reask_number"]
    assert _keys(b.final("1")) == ["voice.cancel_confirm"]
    assert _keys(b.final("7")) == ["voice.reask_yes_no"]
    assert _keys(b.repeat(lang)) == ["voice.repeat"]
    assert _keys(b.repeat(lang)) == ["voice.repeat_short"]  # again right after: short
    assert _keys(b.final("1")) == ["voice.appointment_cancelled"]


@pytest.mark.parametrize("lang", ["en", "ur"])
def test_u5_repeated_staff_hold_is_short(conn, lang) -> None:  # noqa: ANN001
    conv, _ = create_conversation(conn, lang, channel="voice")
    b = VoiceBrain(conn, conv, fake_models(intent=FakeIntent("other")))
    assert _keys(b.staff_hold(lang)) == ["voice.staff_hold"]
    assert _keys(b.staff_hold(lang)) == ["voice.staff_hold_short"]
    assert _keys(b.staff_hold(lang)) == ["voice.staff_hold_short"]


# -- U-6: what the caller said earlier is used --------------------------------------------------
@pytest.mark.parametrize("lang", ["en", "ur"])
def test_u6_doctor_and_day_said_earlier_are_used_for_the_booking(conn, su, world, lang) -> None:  # noqa: ANN001
    conv, _ = create_conversation(conn, lang, channel="voice")
    day = conn.execute("SELECT (starts_at AT TIME ZONE 'Asia/Karachi')::date FROM slots "
                       "WHERE id = %s", (world.slots[0],)).fetchone()[0]  # fmt: skip
    said = {"date": day.isoformat(), "specialty": world.specialty}
    b = VoiceBrain(conn, conv, fake_models(intent=FakeIntent("faq_hours", said)))
    b.consent(True, "key", lang)
    b.final("is the clinic open on that day for that clinic")  # an FAQ turn naming both
    assert b._memory == said
    b.models.intent.intent, b.models.intent.slots = "book_appointment", {}
    turn = b.final("I want to book")
    assert turn.pending == ("slots", {"query": said})  # not asked again
    _pid, _mrn, phone, dob = world.patients[0]
    b.identity_check(phone.lstrip("+"), dob, lang)
    _s, utts = b.identity_code(otp_for(su, phone), turn.pending, lang)
    assert _keys(utts)[1] == "voice.slot_choice_1"  # times on that day, not asked again
    assert "Dr Test Provider" in utts[1].text
    assert _keys(b.final("1")) == ["voice.booking_confirm"]  # the read-back confirms it
    assert b.final("yes").action == "booked" and b._memory == {}  # used up by the booking
