"""End-of-turn state machine (Silero probabilities in, events out; ADR 0025)."""

from services.voice.vad import FRAME_S, Endpointer


def run(probs, **kw):
    ep = Endpointer(**kw)
    return [e for p in probs if (e := ep.push(p))]


def test_end_of_turn_after_400ms_silence() -> None:
    ev = run([0.0] * 5 + [0.9] * 30 + [0.0] * 20)
    assert [e.kind for e in ev] == ["speech_start", "end_of_turn"]
    eot = ev[1]
    assert abs(eot.speech_end_s - 35 * FRAME_S) < 1e-9
    assert 0.38 <= eot.audio_s - eot.speech_end_s <= 0.42


def test_short_pause_does_not_end_the_turn_and_hysteresis_holds() -> None:
    probs = [0.9] * 10 + [0.0] * 8 + [0.4] * 3 + [0.9] * 10 + [0.0] * 13
    assert [e.kind for e in run(probs)] == ["speech_start", "end_of_turn"]


def test_clicks_shorter_than_min_speech_do_not_open_a_turn() -> None:
    assert run([0.9, 0.9, 0.0] * 10, min_speech_ms=200) == []


def test_silence_ms_is_configurable() -> None:
    ev = run([0.9] * 10 + [0.0] * 30, silence_ms=800)
    assert ev[-1].kind == "end_of_turn" and ev[-1].audio_s - ev[-1].speech_end_s >= 0.79
