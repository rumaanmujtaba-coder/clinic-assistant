"""Owner items A-2 and A-3 (manual testing 2026-12-23) through the front-desk API on Postgres.

A-2: every web chat, verified or not, is in Live chats when it was ACTIVE in the last 24 h (the
window used to be on the creation time, so a chat started the day before and still active today
was missing). L-1 (owner 2026-12-24, ADR 0040): the window applies to every conversation; an older
one with an open escalation is on the Escalations page and in the Live queue. Order: active
before ended, then escalations by severity, then the newest activity first.

A-3: a call that hung up (voice_call_events 'call_ended') and a chat idle for
CLINIC_CHAT_IDLE_END_MINUTES are "ended": take-over, staff text and quick replies are refused
(409 conversation_ended, audited); "Add to callback queue" puts it on the ADR 0030 callback list
(append-only staff alert, audited, idempotent while open). Patient-side and emergency paths are
never blocked. Synthetic data; no model is called."""

from __future__ import annotations

import hashlib
import secrets
import uuid

import psycopg
import pytest

import services.chat.api as chat_api
from services.chat.engine import create_conversation
from services.voice.brain import VoiceBrain
from tests.chat.fixtures import FakeIntent, fake_models
from tests.chat.test_chat_api import _keys, _say, _start


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _hs(factory, role: str = "front_desk") -> dict[str, str]:  # noqa: ANN001
    return {"Authorization": f"Bearer {factory.user(role).token}"}


def _old_chat(su, *, created: str, last_msg: str | None, patient_id=None) -> tuple[str, str]:  # noqa: ANN001
    """A chat created `created` ago whose last patient line is `last_msg` ago (su: backdated
    rows; the app path cannot backdate). Returns (id, ref)."""
    ref = "chat:" + secrets.token_hex(16)
    cid = su.execute(
        "INSERT INTO chat_conversations (ref, token_sha256, language, patient_id, created_at) "
        "VALUES (%s, %s, 'en', %s, now() - %s::interval) RETURNING id",
        (ref, hashlib.sha256(secrets.token_bytes(8)).hexdigest(), patient_id, created),
    ).fetchone()[0]
    if last_msg is not None:
        su.execute(
            "INSERT INTO chat_messages (conversation_id, role, body_text, created_at) "
            "VALUES (%s, 'patient', 'hello', now() - %s::interval)",
            (cid, last_msg),
        )
    return str(cid), ref


def _listed(api, hs) -> dict[str, dict]:  # noqa: ANN001
    r = api.get("/frontdesk/conversations", headers=hs)
    assert r.status_code == 200, r.text
    return {c["id"]: c for c in r.json()}


# -- A-2 ------------------------------------------------------------------------------------------
def test_a2_window_is_last_activity_verified_or_not(api, su, factory, chat_templates) -> None:
    hs = _hs(factory)
    pid = factory.patient()
    # started 2 days ago, a message 5 minutes ago: listed (it was missing before A-2)
    unver, _ = _old_chat(su, created="2 days", last_msg="5 minutes")
    ver, _ = _old_chat(su, created="3 days", last_msg="1 hour", patient_id=pid)
    # nothing for 2 days: not listed
    stale, _ = _old_chat(su, created="3 days", last_msg="2 days")
    # L-1: nothing for 2 days and an escalation still open: not in Live chats ...
    esc, ref = _old_chat(su, created="3 days", last_msg="2 days")
    su.execute(
        "INSERT INTO escalations (conversation_ref, channel, source, severity, reason_codes, "
        "raised_by_service, raised_at) VALUES (%s, 'chat', 'rules', 'urgent', '{t.a2}', 'tests', "
        "now() - interval '2 days')",
        (ref,),
    )
    # an escalation inside the window: listed with its severity
    esc_new, ref_new = _old_chat(su, created="3 days", last_msg="1 hour")
    su.execute(
        "INSERT INTO escalations (conversation_ref, channel, source, severity, reason_codes, "
        "raised_by_service) VALUES (%s, 'chat', 'rules', 'urgent', '{t.a2}', 'tests')",
        (ref_new,),
    )
    # a fresh chat through the patient API (unverified)
    body, _h = _start(api, fake_models(intent=FakeIntent("faq_fees")))
    got = _listed(api, hs)
    assert {unver, ver, esc_new, body["id"]} <= set(got)
    assert stale not in got and esc not in got
    assert got[ver]["patient_id"] == str(pid) and got[unver]["patient_id"] is None
    assert got[esc_new]["escalated"] and got[esc_new]["urgency"] == "urgent"
    # ... but never lost: the Live queue still has the old one, unacknowledged
    q = api.get("/frontdesk/queue", headers=hs).json()
    mine = [i for i in q if i["kind"] == "escalation" and i["conversation_id"] == esc]
    assert len(mine) == 1 and mine[0]["acknowledged"] is False


def test_a2_order_severity_then_newest_first(api, su, factory, chat_templates) -> None:
    hs = _hs(factory)
    older, _ = _old_chat(su, created="3 hours", last_msg="4 minutes")
    newer, _ = _old_chat(su, created="3 hours", last_msg="1 minute")
    emerg, ref_e = _old_chat(su, created="3 hours", last_msg="5 minutes")
    review, ref_r = _old_chat(su, created="3 hours", last_msg="2 minutes")
    idle, ref_i = _old_chat(su, created="4 hours", last_msg="3 hours")  # ended (A-3)
    for ref, sev in ((ref_e, "emergency"), (ref_r, "review"), (ref_i, "emergency")):
        su.execute(
            "INSERT INTO escalations (conversation_ref, channel, source, severity, reason_codes, "
            "raised_by_service) VALUES (%s, 'chat', 'rules', %s, '{t.a2}', 'tests')",
            (ref, sev),
        )
    ids = [c["id"] for c in api.get("/frontdesk/conversations", headers=hs).json()]
    # escalations pinned by severity (an older emergency above a newer review) ...
    assert ids.index(emerg) < ids.index(review) < ids.index(newer)
    # ... then newest activity first among the others
    assert ids.index(newer) < ids.index(older)
    rank = {"emergency": 0, "urgent": 1, "review": 2}
    listed = api.get("/frontdesk/conversations", headers=hs).json()
    # L-1: every active one before every ended one, even an ended emergency
    ended = [c["ended"] for c in listed]
    assert ended == sorted(ended) and next(c for c in listed if c["id"] == idle)["ended"]
    listed = [c for c in listed if not c["ended"]]
    esc_ranks = [rank[c["urgency"]] for c in listed if c["escalated"]]
    assert esc_ranks == sorted(esc_ranks)
    n = len(esc_ranks)
    assert all(c["escalated"] for c in listed[:n]) and not any(c["escalated"] for c in listed[n:])


# -- A-3: calls ---------------------------------------------------------------------------------
def _call(conn) -> VoiceBrain:  # noqa: ANN001
    conv, _ = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, fake_models())
    b.consent(True, "key", "en")
    return b


def _audits(su, cid: str, action: str) -> list[dict]:  # noqa: ANN001
    return [r[0] for r in su.execute(
        "SELECT details FROM audit_log WHERE entity_id = %s AND action = %s ORDER BY seq",
        (cid, action),
    ).fetchall()]  # fmt: skip


def test_a3_hung_up_call_is_ended_and_refuses_takeover(api, conn, su, factory) -> None:
    hs = _hs(factory)
    b = _call(conn)
    cid = str(b.conv.id)
    assert _listed(api, hs)[cid]["ended"] is False
    b.event("call_ended", state="ai")
    row = _listed(api, hs)[cid]
    assert row["ended"] and row["ended_reason"] == "call_ended" and not row["waiting_staff"]
    v = api.get(f"/frontdesk/conversations/{cid}", headers=hs).json()
    assert v["ended"] and v["ended_reason"] == "call_ended"
    before = len(v["messages"])
    r = api.post(f"/frontdesk/conversations/{cid}/takeover", headers=hs)
    assert r.status_code == 409 and r.json()["detail"] == "conversation_ended"
    v = api.get(f"/frontdesk/conversations/{cid}", headers=hs).json()
    assert v["mode"] == "ai" and len(v["messages"]) == before  # no "staff joined" notice
    a = _audits(su, cid, "chat.staff_action_refused_ended")
    assert a[-1]["attempted"] == "takeover" and a[-1]["reason"] == "call_ended"


def test_a3_call_ended_while_staff_held_it_refuses_text_and_quick_reply(
    api, conn, su, factory
) -> None:
    hs = _hs(factory)
    b = _call(conn)
    cid = str(b.conv.id)
    assert api.post(f"/frontdesk/conversations/{cid}/takeover", headers=hs).status_code == 200
    b.event("call_ended", state="staff")
    n = su.execute("SELECT count(*) FROM chat_messages WHERE conversation_id = %s",
                   (cid,)).fetchone()[0]  # fmt: skip
    r = api.post(f"/frontdesk/conversations/{cid}/messages", json={"body": "hello"}, headers=hs)
    assert r.status_code == 409 and r.json()["detail"] == "conversation_ended"
    r = api.post(f"/frontdesk/conversations/{cid}/quick-replies",
                 json={"key": "staff.quick.please_hold"}, headers=hs)  # fmt: skip
    assert r.status_code == 409 and r.json()["detail"] == "conversation_ended"
    assert su.execute("SELECT count(*) FROM chat_messages WHERE conversation_id = %s",
                      (cid,)).fetchone()[0] == n  # nothing was sent  # fmt: skip
    assert [a["attempted"] for a in _audits(su, cid, "chat.staff_action_refused_ended")] == [
        "staff_message", "quick_reply"]  # fmt: skip


# -- A-3: chats ---------------------------------------------------------------------------------
def test_a3_idle_chat_is_ended_and_a_new_patient_message_reactivates_it(api, su, factory) -> None:
    hs = _hs(factory)
    cid, _ = _old_chat(su, created="2 hours", last_msg="45 minutes")  # default idle: 30 min
    row = _listed(api, hs)[cid]
    assert row["ended"] and row["ended_reason"] == "idle"
    r = api.post(f"/frontdesk/conversations/{cid}/takeover", headers=hs)
    assert r.status_code == 409 and r.json()["detail"] == "conversation_ended"
    # the patient writes again: live again ("ended" for a chat is derived from idle time)
    su.execute("INSERT INTO chat_messages (conversation_id, role, body_text) "
               "VALUES (%s, 'patient', 'are you there?')", (cid,))  # fmt: skip
    assert _listed(api, hs)[cid]["ended"] is False
    assert api.post(f"/frontdesk/conversations/{cid}/takeover", headers=hs).status_code == 200


def test_a3_idle_time_is_configurable(api, chat_templates, factory, monkeypatch) -> None:
    hs = _hs(factory)
    body, _h = _start(api, fake_models(intent=FakeIntent("faq_fees")))
    assert _listed(api, hs)[body["id"]]["ended"] is False
    monkeypatch.setattr(chat_api, "idle_end_minutes", lambda: -1)  # any age counts as idle
    assert _listed(api, hs)[body["id"]]["ended"] is True


def test_a3_settings_default_is_30_minutes(monkeypatch) -> None:
    from services.api.settings import Settings

    monkeypatch.delenv("CLINIC_CHAT_IDLE_END_MINUTES", raising=False)
    assert Settings(_env_file=None).clinic_chat_idle_end_minutes == 30
    monkeypatch.setenv("CLINIC_CHAT_IDLE_END_MINUTES", "45")
    assert Settings(_env_file=None).clinic_chat_idle_end_minutes == 45


@pytest.mark.safety
def test_a3_ended_never_blocks_the_patient_or_the_emergency_path(
    api, chat_templates, factory, monkeypatch
) -> None:
    hs = _hs(factory)
    body, h = _start(api, fake_models(intent=FakeIntent("book_appointment")))
    monkeypatch.setattr(chat_api, "idle_end_minutes", lambda: -1)
    assert _listed(api, hs)[body["id"]]["ended"]
    out = _say(api, h, "I have crushing chest pain and I am sweating")
    assert out["action"] == "escalated"
    assert {"safety.emergency_advice", "safety.ai_unavailable_handoff"} & set(_keys(out))
    row = _listed(api, hs)[body["id"]]
    assert row["escalated"] and row["urgency"] == "emergency"


# -- A-3: callback queue ------------------------------------------------------------------------
def test_a3_add_to_callback_queue_append_only_audited_idempotent(api, conn, su, factory) -> None:
    fd = factory.user("front_desk")
    hs = {"Authorization": f"Bearer {fd.token}"}
    pid = factory.patient()
    su.execute("UPDATE patients SET phone = '+920012345678' WHERE id = %s", (pid,))
    conv, _ = create_conversation(conn, "en", channel="voice")
    su.execute("UPDATE chat_conversations SET patient_id = %s WHERE id = %s", (pid, conv.id))
    b = VoiceBrain(conn, conv, fake_models())
    b.event("call_ended", state="ai")
    cid = str(conv.id)
    v = api.get(f"/frontdesk/conversations/{cid}", headers=hs).json()
    assert v["patient"]["phone"] == "+920012345678" and v["in_callback_queue"] is False
    r = api.post(f"/frontdesk/conversations/{cid}/callback", headers=hs)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "queued" and r.json()["in_callback_queue"] is True
    again = api.post(f"/frontdesk/conversations/{cid}/callback", headers=hs).json()
    assert again["status"] == "already_queued"
    items = [i for i in api.get("/frontdesk/callbacks", headers=hs).json()
             if str(i["conversation_id"]) == cid]  # fmt: skip
    assert len(items) == 1
    item = items[0]
    assert item["reason"] == "frontdesk_added" and item["phone"] == "+920012345678"
    assert item["status"] == "open"
    acts = _audits(su, cid, "frontdesk.callback_added")
    assert [a["already_queued"] for a in acts] == [False, True]
    # done -> it can be queued again (a new append-only row; the old one is unchanged)
    api.post(f"/frontdesk/callbacks/{item['id']}/outcome", json={"outcome": "done"}, headers=hs)
    assert api.post(f"/frontdesk/conversations/{cid}/callback",
                    headers=hs).json()["status"] == "queued"  # fmt: skip
    assert (
        su.execute(
            "SELECT count(*) FROM staff_alerts WHERE kind = 'frontdesk_callback' "
            "AND session_ref_sha256 = encode(sha256(convert_to(%s, 'UTF8')), 'hex')",
            (conv.ref,),
        ).fetchone()[0]
        == 2
    )
    with pytest.raises(psycopg.Error), su.transaction():
        su.execute("DELETE FROM staff_alerts WHERE kind = 'frontdesk_callback'")


def test_a3_callback_roles_and_unknown_conversation(api, conn, factory) -> None:
    conv, _ = create_conversation(conn, "en")
    for role in ("admin", "nurse", "clinician"):
        r = api.post(f"/frontdesk/conversations/{conv.id}/callback", headers=_hs(factory, role))
        assert r.status_code == 403, role
    r = api.post(f"/frontdesk/conversations/{uuid.uuid4()}/callback", headers=_hs(factory))
    assert r.status_code == 404


# -- owner retest 2026-12-23 15:30 PKT: calls that ended BEFORE the A-3 build ----------------------
def _old_call(su, *, created: str, last_msg: str, ended: str | None, human: str | None,
              staff_id=None) -> str:  # noqa: ANN001  # fmt: skip
    """A call from before the fix (su: backdated rows): optional `call_ended` and staff
    take-over, both `ended` / `human` ago."""
    ref = "voice:" + secrets.token_hex(16)
    cid = su.execute(
        "INSERT INTO chat_conversations (ref, token_sha256, language, channel, created_at) "
        "VALUES (%s, %s, 'en', 'voice', now() - %s::interval) RETURNING id",
        (ref, hashlib.sha256(secrets.token_bytes(8)).hexdigest(), created),
    ).fetchone()[0]
    su.execute(
        "INSERT INTO chat_messages (conversation_id, role, body_text, created_at) "
        "VALUES (%s, 'patient', 'hello', now() - %s::interval)",
        (cid, last_msg),
    )
    if human is not None:
        su.execute(
            "INSERT INTO chat_mode_events (conversation_id, mode, actor_id, created_at) "
            "VALUES (%s, 'human', %s, now() - %s::interval)",
            (cid, staff_id, human),
        )
    if ended is not None:
        su.execute(
            "INSERT INTO voice_call_events (conversation_id, kind, created_at) "
            "VALUES (%s, 'call_ended', now() - %s::interval)",
            (cid, ended),
        )
    return str(cid)


def test_a3_call_hung_up_the_day_before_while_staff_held_it(api, su, factory) -> None:
    """The owner's call: hung up yesterday while staff held it; no 'assistant answering', no
    take-over, no sending; call patient / callback instead."""
    fd = factory.user("front_desk")
    hs = {"Authorization": f"Bearer {fd.token}"}
    cid = _old_call(su, created="23 hours", last_msg="22 hours", ended="22 hours",
                    human="22 hours 30 minutes", staff_id=fd.id)  # fmt: skip
    row = _listed(api, hs)[cid]
    assert row["ended"] and row["ended_reason"] == "call_ended" and not row["waiting_staff"]
    v = api.get(f"/frontdesk/conversations/{cid}", headers=hs).json()
    assert v["ended"] and v["mode"] == "human" and v["patient"] is None  # number not known
    for path, body in (("takeover", None), ("messages", {"body": "hello"}),
                       ("quick-replies", {"key": "staff.quick.call_shortly"})):  # fmt: skip
        r = api.post(f"/frontdesk/conversations/{cid}/{path}", headers=hs, json=body)
        assert r.status_code == 409 and r.json()["detail"] == "conversation_ended", (path, r.text)
    r = api.post(f"/frontdesk/conversations/{cid}/callback", headers=hs)
    assert r.status_code == 200, r.text


def test_a3_call_without_a_hang_up_event_ends_by_last_activity(api, su, factory) -> None:
    """A call whose hang-up was never recorded (e.g. a restart mid-call) still ends: idle."""
    hs = _hs(factory)
    cid = _old_call(su, created="3 hours", last_msg="2 hours", ended=None, human=None)
    row = _listed(api, hs)[cid]
    assert row["ended"] and row["ended_reason"] == "idle"
    r = api.post(f"/frontdesk/conversations/{cid}/takeover", headers=hs)
    assert r.status_code == 409


# -- A-10: the patient ends the chat; a new chat is a new conversation ---------------------------
def test_a10_patient_ends_chat_staff_see_ended_escalation_untouched(
    api, su, factory, chat_templates
) -> None:
    from services.safety.redflag.engine import Route  # noqa: PLC0415
    from tests.chat.fixtures import FakeClassifier  # noqa: PLC0415

    hs = _hs(factory)
    models = fake_models(classifier=FakeClassifier(Route.URGENT_REVIEW, "suspected_cancer"),
                         intent=FakeIntent("other"))  # fmt: skip
    body, h = _start(api, models)
    _say(api, h, "I found a lump in my breast")
    cid = body["id"]
    ref = su.execute("SELECT ref FROM chat_conversations WHERE id = %s", (cid,)).fetchone()[0]
    open_before = su.execute(
        "SELECT id, is_open FROM escalation_status WHERE conversation_ref = %s ORDER BY id", (ref,)
    ).fetchall()
    assert open_before and all(r[1] for r in open_before)
    assert _listed(api, hs)[cid]["ended"] is False
    n_msgs = len(api.get("/chat/conversations/current", headers=h).json()["messages"])
    r = api.post("/chat/conversations/current/end", headers=h)
    assert r.status_code == 200 and r.json()["ended_by_patient"] is True
    assert len(r.json()["messages"]) == n_msgs  # nothing is sent to the patient
    assert api.post("/chat/conversations/current/end", headers=h).status_code == 200  # idempotent
    assert su.execute("SELECT count(*) FROM chat_end_events WHERE conversation_id = %s",
                      (cid,)).fetchone()[0] == 1  # fmt: skip
    assert len(_audits(su, cid, "chat.patient_ended")) == 1
    row = _listed(api, hs)[cid]
    assert row["ended"] and row["ended_reason"] == "patient_ended"
    r = api.post(f"/frontdesk/conversations/{cid}/takeover", headers=hs)
    assert r.status_code == 409 and r.json()["detail"] == "conversation_ended"
    # rule 2: ending the chat never closes or changes an escalation
    assert (
        su.execute(
            "SELECT id, is_open FROM escalation_status WHERE conversation_ref = %s ORDER BY id",
            (ref,),
        ).fetchall()
        == open_before
    )
    # the callback queue is still offered
    assert api.post(f"/frontdesk/conversations/{cid}/callback", headers=hs).status_code == 200


def test_a10_a_later_patient_message_is_still_handled(api, su, factory, chat_templates) -> None:
    hs = _hs(factory)
    body, h = _start(api, fake_models(intent=FakeIntent("faq_hours")))
    api.post("/chat/conversations/current/end", headers=h)
    out = _say(api, h, "What time do you open?")  # never gated: the patient path
    assert _keys({"messages": out["new_messages"]})
    assert out["ended_by_patient"] is False
    assert _listed(api, hs)[body["id"]]["ended"] is False


def test_a10_new_chat_is_a_new_unverified_conversation(api, su, chat_templates) -> None:
    body1, h1 = _start(api, fake_models())
    api.post("/chat/conversations/current/end", headers=h1)
    body2, h2 = _start(api, fake_models())
    assert body2["id"] != body1["id"] and body2["verified"] is False
    assert body2["ended_by_patient"] is False
    assert api.post("/chat/conversations/current/end", headers={}).status_code == 401
