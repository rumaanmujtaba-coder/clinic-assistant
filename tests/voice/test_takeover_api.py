"""Staff takeover of a call (Phase 7 part 2 item 8, ADR 0026 §8) through the front-desk API:
the notices go out on the voice channel, the caller's speech is in the live transcript, staff
text passes the staff-message checks (Urdu script refused on a call while K-3 is off, the
default; with K-3 on, Urdu staff text gets the same deterministic checks + guard B as English and
is spoken only if its TTS conversion succeeds, else refused with the reason; owner-approved rule-7
change, ADR 0039 §9), the call watcher picks up exactly the staff text, and hand-back is refused
while an emergency escalation is open (audited). Synthetic data; no model is called."""

from __future__ import annotations

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.voice.brain import VoiceBrain
from tests.chat.fixtures import fake_models


class _GuardB:
    model_id = "fake-30b"

    def verdict(self, text):  # noqa: ANN001, ANN202
        from services.safety.outbound_guard import OutboundVerdict

        return OutboundVerdict("safe", "ok", "g2", "fake-30b")


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _call(conn):  # noqa: ANN001, ANN202
    conv, _ = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, fake_models())
    b.consent(True, "key", "en")
    return b


@pytest.mark.safety
def test_voice_takeover_staff_text_and_handback_blocked_while_emergency_open(
    api, conn, factory, su, monkeypatch
) -> None:
    monkeypatch.delenv("CLINIC_VOICE_STAFF_URDU", raising=False)  # K-3 default: OFF
    api.app.state.voice_staff_urdu = None
    b = _call(conn)
    rules = VoiceBrain(conn, b.conv, None)
    seen = rules.last_message_id()
    hs = {"Authorization": f"Bearer {factory.user('front_desk').token}"}
    cid = str(b.conv.id)
    listed = {c["id"]: c for c in api.get("/frontdesk/conversations", headers=hs).json()}
    assert listed[cid]["channel"] == "voice"
    t = api.post(f"/frontdesk/conversations/{cid}/takeover", headers=hs).json()
    assert t["mode"] == "human" and t["channel"] == "voice"
    assert t["messages"][-1]["template_key"] == "voice.staff_joined"
    # live transcript while staff hold the call; the rules still run on it
    turn = rules.listen("I have crushing chest pain")
    assert turn.raised_emergency
    t = api.get(f"/frontdesk/conversations/{cid}", headers=hs).json()
    assert "I have crushing chest pain" in [m["text"] for m in t["messages"]
                                            if m["role"] == "patient"]  # fmt: skip
    assert any(e["severity"] == "emergency" and e["open"] for e in t["escalations"])
    # staff text, K-3 off (default): Urdu script refused before any check; English passes
    api.app.state.staff_guard_provider = lambda: _GuardB()
    r = api.post(f"/frontdesk/conversations/{cid}/messages", json={"body": "ہم آپ کو کال کریں گے"},
                 headers=hs)  # fmt: skip
    assert r.status_code == 422 and r.json()["detail"] == "voice_english_only"
    r = api.post(f"/frontdesk/conversations/{cid}/messages",
                 json={"body": "Please stay on the line, I am calling the nurse."},
                 headers=hs).json()  # fmt: skip
    assert r["status"] == "sent"
    mode, rows = rules.staff_poll(seen)
    assert mode == "human"
    assert [k for _i, role, k in rows] == ["voice.staff_joined", None]
    u = rules.staff_utterance(rows[-1][0])
    assert u is not None and u.text == "Please stay on the line, I am calling the nurse."
    # hand-back refused while the emergency is open: the call stays with staff
    r = api.post(f"/frontdesk/conversations/{cid}/handback", headers=hs)
    assert r.status_code == 409 and r.json()["detail"] == "emergency_open"
    assert rules.staff_poll(seen)[0] == "human"
    acts = [
        x[0]
        for x in su.execute(
            "SELECT action FROM audit_log WHERE entity_id = %s ORDER BY seq", (cid,)
        ).fetchall()
    ]
    assert "chat.takeover" in acts and "voice.handback_blocked" in acts
    assert "chat.handback" not in acts


class _CountingGuardB(_GuardB):
    def __init__(self) -> None:
        self.seen: list[str] = []

    def verdict(self, text):  # noqa: ANN001, ANN202
        self.seen.append(text)
        return super().verdict(text)


@pytest.mark.safety
def test_voice_takeover_urdu_staff_text_with_k3_on(api, conn, factory, su) -> None:  # noqa: ANN001
    """K-3 on (CLINIC_VOICE_STAFF_URDU=1): Urdu staff text gets the same deterministic checks and
    guard B as English; it is spoken (Urdu voice, Devanagari TTS form) only if the conversion
    succeeds; otherwise refused with the reason, audited, and nothing is spoken."""
    b = _call(conn)
    rules = VoiceBrain(conn, b.conv, None)
    seen = rules.last_message_id()
    hs = {"Authorization": f"Bearer {factory.user('front_desk').token}"}
    cid = str(b.conv.id)
    api.post(f"/frontdesk/conversations/{cid}/takeover", headers=hs)
    g = _CountingGuardB()
    api.app.state.staff_guard_provider = lambda: g
    api.app.state.voice_staff_urdu = True
    try:
        # a dose: blocked by the deterministic checks, exactly as English would be
        r = api.post(f"/frontdesk/conversations/{cid}/messages",
                     json={"body": "آپ پیناڈول کی دو گولیاں لیں"}, headers=hs)  # fmt: skip
        assert r.status_code == 422 or r.json()["status"] == "blocked"
        # not convertible (mixed script): refused with the reason, never sent
        r = api.post(f"/frontdesk/conversations/{cid}/messages",
                     json={"body": "براہ کرم wait کریں"}, headers=hs)  # fmt: skip
        assert r.status_code == 422
        d = r.json()["detail"]
        assert d["code"] == "voice_urdu_not_convertible" and d["reason_code"] and d["reason"]
        # convertible and safe: guard B sees the Urdu text; spoken in Urdu from the TTS form
        text = "براہ کرم انتظار کریں، ڈاکٹر صاحب ابھی آپ سے بات کریں گے۔"
        r = api.post(f"/frontdesk/conversations/{cid}/messages", json={"body": text},
                     headers=hs).json()  # fmt: skip
        assert r["status"] == "sent" and text in g.seen
        _mode, rows = rules.staff_poll(seen)
        staff = [i for i, _role, k in rows if k is None]
        assert len(staff) == 1  # only the safe text reached the call
        u = rules.staff_utterance(staff[0])
        assert u is not None and u.language == "ur"
        assert u.text == "बराहे करम इंतिज़ार करें, डॉक्टर साहब अभी आप से बात करें गे।"
        acts = [
            x[0]
            for x in su.execute(
                "SELECT action FROM audit_log WHERE entity_id = %s ORDER BY seq", (cid,)
            ).fetchall()
        ]
        assert "voice.staff_urdu_refused" in acts
    finally:
        api.app.state.voice_staff_urdu = None


def test_voice_handback_without_emergency_speaks_the_resume_notice(api, conn, factory) -> None:
    b = _call(conn)
    hs = {"Authorization": f"Bearer {factory.user('front_desk').token}"}
    cid = str(b.conv.id)
    api.post(f"/frontdesk/conversations/{cid}/takeover", headers=hs)
    t = api.post(f"/frontdesk/conversations/{cid}/handback", headers=hs).json()
    assert t["mode"] == "ai" and t["messages"][-1]["template_key"] == "voice.ai_resumed"
