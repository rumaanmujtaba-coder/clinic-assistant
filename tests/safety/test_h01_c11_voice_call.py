"""Voice call safety (Phase 7 part 2, ADR 0026). NEVER weaken this test to make something pass
(CLAUDE.md rule 7).

- H01-C11: on a call the red-flag rules run on EVERY partial transcript, on their own brain (a
  final turn waiting on the models never delays them), and an emergency raised on a partial is
  acted on at once: playback stops, queued output is dropped, the emergency template + hand-off
  offer are spoken, staff are alerted; the end of the turn is not awaited. Barge-in never cuts
  the emergency template, and it is never dropped from the queue.
- H03-C13: a call speaks only utterances created by the voice transport AFTER the outbound gate
  passed the message (a refused template produces no audio at all).
- H13-C5: key 0 / "staff" reaches the front desk in every call state, including after consent
  was declined and during an emergency; declining consent stops transcription.
"""

from __future__ import annotations

import asyncio
import time

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.voice.brain import VoiceBrain
from services.voice.orchestrator import CallOrchestrator, State
from tests.chat.fixtures import fake_models
from tests.voice.test_orchestrator import FakeBrain, FakeClient, FakeSpeaker, U, _idle

pytestmark = pytest.mark.safety


def _run(fn, *, brain=None, rules_brain=None, **kw):  # noqa: ANN001, ANN003, ANN202
    async def main():  # noqa: ANN202
        b = brain or FakeBrain()
        sp, cl = FakeSpeaker(**kw), FakeClient()
        o = CallOrchestrator(b, sp, cl, rules_brain=rules_brain, consent_wait_s=5)
        await o.start()
        try:
            await fn(o, b, sp, cl)
        finally:
            await o.end()

    asyncio.run(main())


async def _consent(o: CallOrchestrator) -> None:
    """Owner decision 2026-12-22 (ADR 0032 §1, V-1): the caller first hears the consent question
    (the disclosure plays to its end), then presses 1; the call is then really ACTIVE."""
    t0 = time.perf_counter()
    while not o._disclosure_heard and time.perf_counter() - t0 < 5:
        await asyncio.sleep(0.01)
    assert o._disclosure_heard
    await o.on_key("1")
    assert o.state is State.ACTIVE


# -- H01-C11 ------------------------------------------------------------------------------------
def test_h01_c11_rules_on_every_partial_and_interrupt_before_the_final() -> None:
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        b.emergency_on = "chest pain"
        await _consent(o)
        await _idle(o)
        o.say([U("faq.hours"), U("voice.menu")])
        await asyncio.sleep(0.03)
        for t in ("I", "I have", "I have chest pain", "I have chest pain and"):
            await o.feed({"type": "partial", "text": t})
        assert [c[1] for c in b.calls if c[0] == "partial"] == [
            "I", "I have", "I have chest pain", "I have chest pain and"]  # fmt: skip
        assert {"type": "stop"} in cl.events and {"type": "emergency"} in cl.events
        await _idle(o)
        assert sp.started[-2:] == ["safety.emergency_advice", "safety.handoff_offer"]
        assert "voice.menu" not in sp.started[sp.started.index("faq.hours") :]
        assert not any(c[0] == "final" for c in b.calls)  # acted before any end of turn

    _run(run)


def test_h01_c11_partial_rules_not_delayed_by_a_final_turn_in_flight() -> None:
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        b.final_delay = 1.0  # the models are slow
        await _consent(o)
        await o.feed({"type": "final", "text": "can I book for tomorrow"})
        await asyncio.sleep(0.05)  # the final turn is now holding the main brain
        t0 = time.perf_counter()
        await o.feed({"type": "partial", "text": "and I have chest pain"})
        assert time.perf_counter() - t0 < 0.5
        assert ("partial", "and I have chest pain") in rules.calls

    rules = FakeBrain()
    rules.emergency_on = "chest pain"
    _run(run, rules_brain=rules)


def test_h01_c11_emergency_is_spoken_once_and_never_cut_by_barge_in() -> None:
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        b.emergency_on = "can't breathe"
        await _consent(o)
        await o.on_asr({"type": "partial", "text": "I can't breathe"})
        await asyncio.sleep(0.02)
        for _ in range(3):
            await o.on_asr({"type": "speech_start"})
            await asyncio.sleep(0.01)
        await _idle(o, 5)
        assert sp.finished.count("safety.emergency_advice") == 1
        assert "safety.emergency_advice" in sp.finished

    _run(run, chunks=10)


# -- H03-C13 ------------------------------------------------------------------------------------
@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def test_h03_c13_only_gate_passed_messages_are_spoken(conn, su) -> None:
    conv, _ = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, fake_models())
    assert not b.send("no.such_template", "en").allowed
    assert not b.send("chat.slots_offered", "en").allowed  # not a voice template
    assert b.take_spoken() == []
    # human takeover: the gate refuses every AI send -> nothing to speak
    su.execute("INSERT INTO chat_mode_events (conversation_id, mode, actor_id) SELECT %s, "
               "'human', id FROM users WHERE role = 'front_desk' LIMIT 1", (conv.id,))  # fmt: skip
    b2 = VoiceBrain(conn, conv.__class__(**{**conv.__dict__, "mode": "human"}), fake_models())
    assert not b2.send("voice.menu", "en").allowed and b2.take_spoken() == []
    # and every spoken utterance is a gate-recorded voice patient message
    b3 = VoiceBrain(conn, create_conversation(conn, "ur", channel="voice")[0], fake_models())
    utts = b3.disclosure() + b3.consent(True, "key", "ur")
    ids = [u.message_id for u in utts]
    rows = su.execute("SELECT count(*) FROM patient_messages WHERE id = ANY(%s) AND channel = "
                      "'voice' AND gate_result = 'pass'", (ids,)).fetchone()[0]  # fmt: skip
    assert rows == len(ids) == 3


# -- H13-C5 -------------------------------------------------------------------------------------
@pytest.mark.parametrize("state", ["consent", "active", "declined", "emergency", "transferred"])
def test_h13_c5_key_0_reaches_staff_in_every_state(state) -> None:  # noqa: ANN001
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        if state == "active":
            await _consent(o)
        elif state == "declined":
            await o.on_asr({"type": "final", "text": "no"})
            assert o.state is State.DECLINED and not o.listening_to_asr
        elif state == "emergency":
            b.emergency_on = "chest pain"
            await _consent(o)
            await o.on_asr({"type": "partial", "text": "chest pain"})
        elif state == "transferred":
            await o.on_key("0")
        # owner decision 2026-12-22: each case is really in its intended state first
        intended = {"consent": State.CONSENT, "active": State.ACTIVE, "declined": State.DECLINED,
                    "emergency": State.TRANSFERRED,  # the emergency moved the call to staff
                    "transferred": State.TRANSFERRED}[state]  # fmt: skip
        assert o.state is intended
        if state == "emergency":
            assert o.emergency_spoken
        await o.on_key("0")
        assert b.calls[-1] == ("staff", "key")
        await _idle(o, 5)
        assert sp.finished[-1] == "voice.transfer"

    _run(run)
