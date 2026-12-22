"""H10 / rule 2 (owner item D-b): while an emergency escalation is open on a conversation, staff
cannot hand it back to the assistant, for chats AND calls (ADR 0026 §8 extended to chat):
409 `emergency_open`, audited (`chat.handback_blocked` / `voice.handback_blocked`), the mode
stays `human` and no `chat.handback` is recorded. Only a clinician's resolution (a new
escalation_resolutions row with a reason) lifts the block. Synthetic data; no model is called.
NEVER weaken this test to make it pass (CLAUDE.md rule 7)."""

from __future__ import annotations

import psycopg
import pytest

from services.chat.engine import create_conversation

pytestmark = pytest.mark.safety


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _escalate(su, ref, severity, channel):  # noqa: ANN001, ANN202
    return su.execute(
        "INSERT INTO escalations (conversation_ref, channel, source, severity, reason_codes, "
        "raised_by_service) VALUES (%s, %s, 'rules', %s, ARRAY['test.d_b'], 'test') "
        "RETURNING id",
        (ref, channel, severity),
    ).fetchone()[0]


def _acts(su, cid) -> list[str]:  # noqa: ANN001
    q = "SELECT action FROM audit_log WHERE entity_id = %s ORDER BY seq"
    return [r[0] for r in su.execute(q, (cid,)).fetchall()]


@pytest.mark.parametrize("channel", ["chat", "voice"])
def test_handback_refused_while_emergency_open_then_allowed_after_resolution(
    api, conn, su, factory, channel
) -> None:
    conv, _ = create_conversation(conn, "en", channel=channel)
    cid = str(conv.id)
    hs = {"Authorization": f"Bearer {factory.user('front_desk').token}"}
    assert api.post(f"/frontdesk/conversations/{cid}/takeover", headers=hs).json()["mode"] == (
        "human"
    )
    eid = _escalate(su, conv.ref, "emergency", channel)
    for _ in range(2):  # every attempt is refused and audited
        r = api.post(f"/frontdesk/conversations/{cid}/handback", headers=hs)
        assert r.status_code == 409 and r.json()["detail"] == "emergency_open"
    assert api.get(f"/frontdesk/conversations/{cid}", headers=hs).json()["mode"] == "human"
    blocked = "voice.handback_blocked" if channel == "voice" else "chat.handback_blocked"
    acts = _acts(su, cid)
    assert acts.count(blocked) == 2 and "chat.handback" not in acts
    # a non-emergency open escalation does not block; the open emergency still does
    _escalate(su, conv.ref, "urgent", channel)
    assert api.post(f"/frontdesk/conversations/{cid}/handback", headers=hs).status_code == 409
    # only a clinician's resolution lifts the block
    clin = factory.user("clinician")
    conn.execute("SELECT clinic.resolve_escalation(%s, %s, %s)",
                 (eid, clin.token, "seen by clinician, resolved"))  # fmt: skip
    r = api.post(f"/frontdesk/conversations/{cid}/handback", headers=hs)
    assert r.status_code == 200 and r.json()["mode"] == "ai"
    assert "chat.handback" in _acts(su, cid)


def test_chat_handback_without_emergency_is_unchanged(api, conn, su, factory) -> None:
    conv, _ = create_conversation(conn, "en")
    cid = str(conv.id)
    hs = {"Authorization": f"Bearer {factory.user('front_desk').token}"}
    api.post(f"/frontdesk/conversations/{cid}/takeover", headers=hs)
    _escalate(su, conv.ref, "urgent", "chat")
    r = api.post(f"/frontdesk/conversations/{cid}/handback", headers=hs)
    assert r.status_code == 200 and r.json()["mode"] == "ai"
    assert r.json()["messages"][-1]["template_key"] == "chat.ai_resumed"
