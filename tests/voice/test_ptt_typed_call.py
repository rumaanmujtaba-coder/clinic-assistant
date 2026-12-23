"""Browser call input (owner decision 2026-12-23, ADR 0036): push-to-talk mode, "Type instead",
and keyboard digits 0-9 as keypad presses in every call state.

Orchestrator tests use fake brains (no audio, GPU, model). The typed-line tests use Postgres and
the real VoiceBrain with fake models. Synthetic data only."""

from __future__ import annotations

import asyncio
import dataclasses

import psycopg
import pytest

from services.chat.engine import create_conversation, messages
from services.voice import audio_config
from services.voice import brain as vb
from services.voice.app import silence
from services.voice.brain import VoiceBrain
from services.voice.orchestrator import TYPED_MAX_CHARS, CallOrchestrator, State
from tests.chat.fixtures import FakeIntent, fake_models
from tests.voice.test_call_fixes import EXPECTED_KEY_PROMPT, FAST, Brain, _to_state, _until
from tests.voice.test_orchestrator import FakeClient, FakeSpeaker


class MarkBrain(Brain):
    """Records the input method in force when a turn is stored (as VoiceBrain stores it)."""

    def __init__(self) -> None:
        super().__init__()
        self.input_method: str | None = None
        self.methods: list[tuple[str, str | None]] = []

    def final(self, text):  # noqa: ANN001, ANN201
        self.methods.append((text, self.input_method))
        return super().final(text)


def _call(coro_fn, *, grace_ms: int = 0, chunks: int = 40, chunk_s: float = 0.02, **kw):  # noqa: ANN001, ANN003, ANN202
    async def main():  # noqa: ANN202
        brain, speaker, client = MarkBrain(), FakeSpeaker(chunks, chunk_s), FakeClient()
        audio = {
            k: dataclasses.replace(v, barge_grace_ms=grace_ms, barge_tail_ms=0)
            for k, v in audio_config.DEFAULTS.items()
        }
        o = CallOrchestrator(brain, speaker, client, audio=audio, **{**FAST, **kw})
        await o.start()
        o._disclosure_heard = True  # V-1: the caller heard the question first
        try:
            await coro_fn(o, brain, speaker, client)
        finally:
            await o.end()

    asyncio.run(main())


async def _active_and_speaking(o, brain) -> None:  # noqa: ANN001
    await o.on_key("1")
    await _until(lambda: not o.playing)
    brain.final_reply = ["faq.hours", "voice.menu"]
    await o.on_asr({"type": "final", "text": "when do you open"})
    await _until(lambda: o.current is not None and o._speaking_since is not None)


# -- push-to-talk --------------------------------------------------------------------------------
def test_ptt_hands_free_is_the_default_and_mic_ignored_outside_the_hold() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        assert not o.ptt and o.accepts_audio()  # hands-free default
        assert await o.set_ptt(True) > 0  # closes anything open when the mode changes
        assert ("event", "ptt_mode", {"on": True}) in brain.calls
        assert not o.accepts_audio()
        await o.on_key("1")
        await o.ptt_press()
        assert o.accepts_audio()
        ms = await o.ptt_release()
        assert not o.accepts_audio()
        assert ms == audio_config.DEFAULTS["en"].vad.silence_ms + 160
        assert len(silence(ms)) % 1024 == 0 and len(silence(ms)) / 32 >= ms  # whole VAD frames
        assert await o.ptt_release() == 0  # a second release does nothing
        await o.set_ptt(False)
        assert o.accepts_audio() and ("event", "ptt_mode", {"on": False}) in brain.calls

    _call(run)


def test_ptt_press_stops_the_assistant_at_once_even_in_the_grace_window() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.set_ptt(True)
        await _active_and_speaking(o, brain)
        await o.ptt_press()  # 0.0x s into our speaking: an explicit press is not echo
        assert not o.playing and {"type": "stop"} in client.events
        ev = [c for c in brain.calls if c[:2] == ("event", "barge_in")]
        assert ev and ev[-1][2]["cancelled"] >= 1 and "grace_kept" not in ev[-1][2]
        await o.on_asr({"type": "speech_start"})  # the ASR's own onset of the held speech
        await o.on_asr({"type": "final", "text": "I want to book an appointment"})
        assert ("final", "I want to book an appointment") in brain.calls  # a normal turn
        await o.ptt_release()

    _call(run, grace_ms=3000)


def test_ptt_press_never_cuts_the_emergency_advice() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.set_ptt(True)
        await o.on_key("1")
        await _until(lambda: not o.playing)
        await o.ptt_press()
        brain.emergency_on = "chest pain"
        await o.on_asr({"type": "partial", "text": "I have chest pain"})  # emergency as hands-free
        await _until(lambda: o.current is not None)
        assert o.current.template_key == "safety.emergency_advice"
        await o.ptt_release()
        await o.ptt_press()  # pressed again over the advice: it is not cut
        assert o.current is not None and o.current.template_key == "safety.emergency_advice"
        await _until(lambda: not o.playing)
        assert "safety.emergency_advice" in speaker.finished and o.state is State.TRANSFERRED

    _call(run, chunks=10, chunk_s=0.02)


@pytest.mark.parametrize("lang_key", ["1", "2"])
def test_ptt_works_in_both_languages(lang_key) -> None:  # noqa: ANN001
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.set_ptt(True)
        await o.on_key(lang_key)
        await _until(lambda: not o.playing)
        assert o.language == ("en" if lang_key == "1" else "ur")
        await o.ptt_press()
        await o.on_asr({"type": "final", "text": "میں اپائنٹمنٹ بک کرنا چاہتا ہوں"})
        ms = await o.ptt_release()
        assert ms == audio_config.DEFAULTS[o.language].vad.silence_ms + 160
        assert ("final", "میں اپائنٹمنٹ بک کرنا چاہتا ہوں") in brain.calls

    _call(run)


# -- "Type instead" ------------------------------------------------------------------------------
def test_typed_turn_goes_through_the_pipeline_marked_typed_and_audited() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _active_and_speaking(o, brain)
        await o.on_text("  change  ")
        assert not o.playing  # like a key: the assistant stops and listens
        await _until(lambda: ("change", "typed") in brain.methods)
        ev = [c for c in brain.calls if c[:2] == ("event", "typed_turn")]
        assert ev and ev[-1][2] == {"chars": 6, "state": "active"}  # length only, never text
        await o.on_key("1")  # a key answering the question is marked "key"
        await _until(lambda: ("1", "key") in brain.methods)
        await o.on_asr({"type": "final", "text": "the first one"})  # spoken: no mark
        await _until(lambda: ("the first one", None) in brain.methods)
        assert brain.input_method is None

    _call(run, chunks=10, chunk_s=0.02)


def test_typed_short_answers_are_never_unclear_audio() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await _until(lambda: not o.playing)
        for text in ("one", "ji haan", "2", "کینسل"):
            await o.on_text(text)
            await _until(lambda t=text: (t, "typed") in brain.methods)
        assert not any(c[0] == "unclear" for c in brain.calls)

    _call(run)


def test_typed_staff_request_and_typed_consent_keep_their_rules() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_text("yes")  # consent by typing, after the question was heard
        await _until(lambda: o.state is State.ACTIVE)
        assert ("consent", True, "typed", "en") in brain.calls
        await o.on_text("staff please")
        await _until(lambda: o.state is State.TRANSFERRED)
        assert ("staff", "typed") in brain.calls

    _call(run)


def test_typed_consent_before_the_question_is_heard_is_not_consent() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        o._disclosure_heard = False
        await o.on_text("yes")
        await _until(lambda: any(c[:2] == ("event", "consent_early_key") for c in brain.calls))
        assert o.state is State.CONSENT

    _call(run)


def test_typed_emergency_words_raise_like_speech() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await _until(lambda: not o.playing)
        brain.emergency_on = "chest pain"
        brain.final_reply = []
        await o.on_text("I have chest pain")
        # the fake raises on its rules (partial); the real path is tested on VoiceBrain below
        await _until(lambda: ("I have chest pain", "typed") in brain.methods)

    _call(run)


def test_typed_text_is_ignored_after_a_decline_and_capped() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_asr({"type": "final", "text": "no"})
        await _until(lambda: o.state is State.DECLINED)
        n = len(brain.calls)
        await o.on_text("I want to book")
        await asyncio.sleep(0.05)
        assert not any(c[0] in ("final", "event") and "book" in str(c) for c in brain.calls[n:])
        assert not any(c[:2] == ("event", "typed_turn") for c in brain.calls[n:])

    _call(run)
    assert TYPED_MAX_CHARS == 300


# -- keyboard digits = keypad presses in every call state (R-1) -----------------------------------
@pytest.mark.parametrize("state", list(EXPECTED_KEY_PROMPT))
def test_every_digit_gets_an_answer_in_every_state(state) -> None:  # noqa: ANN001
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _to_state(o, brain, speaker, state)
        for d in "123456789":
            if o.state is not state:
                break  # a digit moved the call on (consent, a choice): that is an answer
            n_calls, n_started = len(brain.calls), len(speaker.started)
            await o.on_key(d)
            await _until(
                lambda c=n_calls, st=n_started: len(brain.calls) > c or len(speaker.started) > st
            )
        await o.on_key("0")
        await _until(lambda: any(c[0] == "staff" for c in brain.calls) or state is State.STAFF)

    from tests.voice import test_call_fixes as cf

    async def main() -> None:
        b, sp, cl = cf.Brain(), FakeSpeaker(2, 0.01), FakeClient()
        o = CallOrchestrator(b, sp, cl, **FAST)
        await o.start()
        o._disclosure_heard = True
        try:
            await run(o, b, sp, cl)
        finally:
            await o.end()

    asyncio.run(main())


# -- the stored lines (VoiceBrain, Postgres) ------------------------------------------------------
@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    vb.reset_verifier_for_tests()
    with psycopg.connect(
        **settings.conn_kwargs("app", test_db), autocommit=True, options="-c search_path=clinic"
    ) as c:
        yield c


def test_typed_line_is_stored_marked_and_shown_to_staff_as_typed(conn) -> None:  # noqa: ANN001
    conv, _ = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, fake_models(intent=FakeIntent("other", {})))
    b.consent(True, "key", "en")
    b.input_method = "typed"
    b.final("when are you open")
    b.input_method = None
    b.final("thank you")
    staff = [m for m in messages(conn, conv.id, staff=True) if m["role"] == "patient"]
    assert [(m["text"], m.get("input")) for m in staff] == [
        ("when are you open", "typed"),
        ("thank you", None),
    ]


@pytest.mark.parametrize("lang", ["en", "ur"])
def test_typed_emergency_on_the_real_brain_escalates(conn, lang) -> None:  # noqa: ANN001
    conv, _ = create_conversation(conn, lang, channel="voice")
    b = VoiceBrain(conn, conv, fake_models(intent=FakeIntent("other", {})))
    b.consent(True, "key", lang)
    b.input_method = "typed"
    text = "I have crushing chest pain" if lang == "en" else "مجھے سینے میں شدید درد ہے"
    turn = b.final(text)
    assert turn.emergency and turn.spoke_emergency
    assert "safety.emergency_advice" in [u.template_key for u in turn.utterances]


def test_input_method_is_patient_lines_only_and_closed(conn, su) -> None:  # noqa: ANN001
    conv, _ = create_conversation(conn, "en", channel="voice")
    for role, method in (("patient", "spoken"), ("staff", "typed")):
        with pytest.raises(psycopg.errors.CheckViolation):
            su.execute(
                "INSERT INTO clinic.chat_messages (conversation_id, role, body_text, "
                "author_id, input_method) VALUES (%s, %s, 'x', "
                "(SELECT id FROM clinic.users LIMIT 1), %s)",
                (conv.id, role, method),
            )
