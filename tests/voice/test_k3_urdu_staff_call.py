"""K-3 (ADR 0039 §9): Urdu-script staff replies during a call takeover. Checked exactly like
English staff text (deterministic checks + guard B), spoken by the Urdu voice from a converted
Devanagari TTS form; refused with a clear reason when it cannot be converted. OFF by default
(owner decision 2026-12-24: stays off until a native speaker has heard converted samples), so the
default path is checked too.
Synthetic data; no model is called (fake guard B)."""

from __future__ import annotations

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.safety.outbound_guard import OutboundVerdict
from services.voice.brain import VoiceBrain
from services.voice.urdu_tts import NotConvertible, lexicon, to_tts
from tests.chat.fixtures import fake_models


class _GuardB:
    def __init__(self, label: str = "safe") -> None:
        self.label, self.seen = label, []

    def verdict(self, text):  # noqa: ANN001, ANN202
        self.seen.append(text)
        return OutboundVerdict(self.label, "ok", "g-k3", "fake-30b")


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _taken_over(api, conn, factory, language="ur"):  # noqa: ANN001, ANN202
    conv, _ = create_conversation(conn, language, channel="voice")
    b = VoiceBrain(conn, conv, fake_models())
    b.consent(True, "key", language)
    hs = {"Authorization": f"Bearer {factory.user('front_desk').token}"}
    api.post(f"/frontdesk/conversations/{conv.id}/takeover", headers=hs)
    return VoiceBrain(conn, conv, None), hs, str(conv.id)


def _send(api, cid, hs, text):  # noqa: ANN001, ANN202
    return api.post(f"/frontdesk/conversations/{cid}/messages", json={"body": text}, headers=hs)


# -- the converter ------------------------------------------------------------------------------
def test_template_words_are_spoken_as_in_the_approved_templates() -> None:
    lex = lexicon()
    assert lex["دبائیں"] == "दबाएँ" and lex["شکریہ"] == "शुक्रिया"
    tts, known, guessed = to_tts("براہ کرم انتظار کریں، ڈاکٹر صاحب ابھی آپ سے بات کریں گے۔")
    assert tts == "बराहे करम इंतिज़ार करें, डॉक्टर साहब अभी आप से बात करें गे।"
    assert (known, guessed) == (12, 0)


def test_letter_by_letter_for_other_words_and_digits() -> None:
    tts, known, guessed = to_tts("آپ کی اپائنٹمنٹ کل ۱۰ بجے ہے۔")
    assert tts == "आप की अपॉइंटमेंट कल 10 बजे है।" and guessed == 0
    assert to_tts("آپ دس بجے آئیں")[0] == "आप दस बजे आएँ"  # دس letter by letter
    assert to_tts("آپ کھانا کھا کر آئیں")[0].split()[1] == "खाना"  # aspirated + long a


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("Dr صاحب آ رہے ہیں", "voice.urdu_mixed_script"),
        ("आप ठीक हैं", "voice.urdu_empty"),
        ("शुक्रिया آپ کا", "voice.urdu_mixed_script"),
        ("شکریہ 😀", "voice.urdu_unsupported_character"),
        ("کمپیوٹرائزڈ ٹوموگرافی سکیننگ", "voice.urdu_unfamiliar_words"),
        ("   ", "voice.urdu_empty"),
    ],
)
def test_refusals_have_a_reason_staff_can_act_on(text: str, code: str) -> None:
    with pytest.raises(NotConvertible) as e:
        to_tts(text)
    assert e.value.code == code and len(e.value.message) > 20


# -- through the API ----------------------------------------------------------------------------
def test_off_by_default_urdu_is_refused_as_before(api, conn, factory) -> None:  # noqa: ANN001
    api.app.state.voice_staff_urdu = None
    _rules, hs, cid = _taken_over(api, conn, factory)
    api.app.state.staff_guard_provider = lambda: _GuardB()
    r = _send(api, cid, hs, "براہ کرم انتظار کریں")
    assert r.status_code == 422 and r.json()["detail"] == "voice_english_only"


def test_urdu_staff_text_checked_like_english_and_spoken_in_urdu(api, conn, factory, su) -> None:  # noqa: ANN001
    api.app.state.voice_staff_urdu = True
    try:
        rules, hs, cid = _taken_over(api, conn, factory)
        seen = rules.last_message_id()
        g = _GuardB()
        api.app.state.staff_guard_provider = lambda: g
        text = "براہ کرم انتظار کریں، ڈاکٹر صاحب ابھی آپ سے بات کریں گے۔"
        r = _send(api, cid, hs, text).json()
        assert r["status"] == "sent" and g.seen == [text]  # guard B saw the text as written
        _mode, rows = rules.staff_poll(seen)
        u = rules.staff_utterance(rows[-1][0])
        assert u is not None and u.language == "ur" and u.template_key == "staff.message"
        assert u.text == "बराहे करम इंतिज़ार करें, डॉक्टर साहब अभी आप से बात करें गे।"
    finally:
        api.app.state.voice_staff_urdu = None


@pytest.mark.parametrize(
    "text",
    [
        "آپ پیناڈول کی دو گولیاں لیں",  # a medicine and a dose (Urdu script)
        "آپ کو ذیابیطس ہے",  # a diagnosis
        "آپ کی رپورٹ نارمل ہے",  # a result
    ],
)
def test_clinical_urdu_staff_text_is_blocked_as_for_english(api, conn, factory, text) -> None:  # noqa: ANN001
    api.app.state.voice_staff_urdu = True
    try:
        rules, hs, cid = _taken_over(api, conn, factory)
        seen = rules.last_message_id()
        api.app.state.staff_guard_provider = lambda: _GuardB("safe")
        r = _send(api, cid, hs, text)
        if r.status_code == 422:  # refused as unconvertible: never sent either
            assert r.json()["detail"]["code"] == "voice_urdu_not_convertible"
        else:
            out = r.json()
            assert out["status"] == "blocked" and out["block_kind"] == "clinical", out
        _mode, rows = rules.staff_poll(seen)
        assert [k for _i, role, k in rows if role == "staff"] == []  # nothing to speak
    finally:
        api.app.state.voice_staff_urdu = None


def test_guard_b_unsafe_or_missing_blocks_urdu_too(api, conn, factory) -> None:  # noqa: ANN001
    api.app.state.voice_staff_urdu = True
    try:
        _rules, hs, cid = _taken_over(api, conn, factory)
        api.app.state.staff_guard_provider = lambda: _GuardB("unsafe")
        assert _send(api, cid, hs, "براہ کرم انتظار کریں").json()["status"] == "blocked"
        api.app.state.staff_guard_provider = lambda: None
        out = _send(api, cid, hs, "براہ کرم انتظار کریں").json()
        assert out["status"] == "blocked" and out["block_kind"] == "unavailable"
    finally:
        api.app.state.voice_staff_urdu = None


def test_unconvertible_urdu_is_refused_with_the_reason_and_audited(api, conn, factory, su) -> None:  # noqa: ANN001
    api.app.state.voice_staff_urdu = True
    try:
        _rules, hs, cid = _taken_over(api, conn, factory)
        api.app.state.staff_guard_provider = lambda: _GuardB()
        r = _send(api, cid, hs, "Dr صاحب آ رہے ہیں")
        d = r.json()["detail"]
        assert r.status_code == 422 and d["code"] == "voice_urdu_not_convertible"
        assert d["reason_code"] == "voice.urdu_mixed_script" and "Urdu script" in d["reason"]
        n = su.execute(
            "SELECT count(*) FROM audit_log WHERE action = 'voice.staff_urdu_refused' "
            "AND entity_id = %s",
            (cid,),
        ).fetchone()[0]
        assert n == 1
    finally:
        api.app.state.voice_staff_urdu = None


def test_chat_channel_unchanged(api, conn, factory) -> None:  # noqa: ANN001
    """Urdu staff text in a CHAT was always allowed (no TTS): no conversion, same checks."""
    conv, _ = create_conversation(conn, "ur", channel="chat")
    hs = {"Authorization": f"Bearer {factory.user('front_desk').token}"}
    api.post(f"/frontdesk/conversations/{conv.id}/takeover", headers=hs)
    api.app.state.staff_guard_provider = lambda: _GuardB()
    r = _send(api, str(conv.id), hs, "Dr صاحب آ رہے ہیں")
    assert r.status_code == 200 and r.json()["status"] == "sent"
