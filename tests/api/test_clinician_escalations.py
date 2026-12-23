"""Clinician Escalations page (owner items E-y / E-z, 2026-12-22) through the API on Postgres:
every open escalation is listed, including unverified conversations and voice calls, emergencies
first then newest (A-6); the view carries the transcript and triage; only a clinician closes
one (a new resolution row + an audit entry, the escalation row unchanged); "assigned to me" +
badge count (append-only alert_actions.assignee_id, migration 0019); closing one escalation
lowers the triage floor only by that escalation (H02-C2). Synthetic data; no model is called."""

from __future__ import annotations

import uuid
from datetime import datetime

import psycopg
import pytest

from services.chat.engine import create_conversation


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _esc(worker_conn, ref, severity, codes, patient_id=None, channel="chat"):  # noqa: ANN001, ANN201
    return worker_conn.execute(
        "INSERT INTO escalations (patient_id, conversation_ref, channel, source, severity, "
        "reason_codes, raised_by_service) VALUES (%s, %s, %s, 'rules', %s, %s, 'turn_engine') "
        "RETURNING id",
        (patient_id, ref, channel, severity, codes),
    ).fetchone()[0]


def _hs(factory, role: str):  # noqa: ANN001, ANN202
    a = factory.user(role)
    return a, {"Authorization": f"Bearer {a.token}"}


def _snapshot(su, esc):  # noqa: ANN001, ANN202
    return su.execute("SELECT to_jsonb(e) FROM escalations e WHERE id = %s", (esc,)).fetchone()


_RANK = {"emergency": 0, "urgent": 1, "review": 2}


def test_lists_all_open_incl_unverified_and_calls_emergencies_first(
    api,
    conn,
    factory,
    worker_conn,
    su,  # noqa: ANN001
) -> None:
    chat, _ = create_conversation(conn, "en")  # unverified chat (patient_id NULL)
    call, _ = create_conversation(conn, "ur", channel="voice")
    su.execute(
        "INSERT INTO chat_messages (conversation_id, role, body_text) "
        "VALUES (%s, 'patient', 'My face is drooping on one side')",
        (call.id,),
    )
    urgent = _esc(worker_conn, chat.ref, "urgent", ["obstetric.bleeding"])
    emerg = _esc(worker_conn, call.ref, "emergency", ["stroke.face"], channel="voice")
    _, hs = _hs(factory, "clinician")
    items = api.get("/escalations/clinician", headers=hs).json()
    # emergencies first, then urgent, then NEWEST first (owner item A-6, 2026-12-23)
    keys = [(_RANK[i["severity"]], -datetime.fromisoformat(i["raised_at"]).timestamp())
            for i in items]  # fmt: skip
    assert keys == sorted(keys)
    ids = [i["id"] for i in items]
    assert ids.index(str(emerg)) < ids.index(str(urgent))
    u = next(i for i in items if i["id"] == str(urgent))
    assert u["patient"] is None and u["conversation_id"] == str(chat.id)
    assert u["conversation_channel"] == "chat" and u["reason_codes"] == ["obstetric.bleeding"]
    assert u["assignee"] is None and u["assigned_to_me"] is False and u["floor"] == "urgent"
    e = next(i for i in items if i["id"] == str(emerg))
    assert e["conversation_channel"] == "voice" and e["channel"] == "voice"
    view = api.get(f"/escalations/{emerg}/view", headers=hs).json()
    assert view["conversation_id"] == str(call.id) and view["is_open"] is True
    assert view["messages"] and view["messages"][0]["role"] == "patient"
    assert [x["id"] for x in view["conversation_escalations"]] == [str(emerg)]
    assert view["triage_results"] == [] and view["triage"] is None


def test_view_carries_latest_triage(api, conn, factory, worker_conn, su) -> None:  # noqa: ANN001
    chat, _ = create_conversation(conn, "en")
    esc = _esc(worker_conn, chat.ref, "urgent", ["chest_pain"])
    su.execute(
        "INSERT INTO triage_results (intake_ref, urgency, rationale, origin, model_id, "
        "prompt_version) VALUES (%s, 'urgent', 'rule.chest_pain;floor', 'ai', 'm', 'p')",
        (chat.ref,),
    )
    _, hs = _hs(factory, "clinician")
    view = api.get(f"/escalations/{esc}/view", headers=hs).json()
    assert view["triage"]["urgency"] == "urgent" and view["triage"]["state"] == "draft"
    assert view["triage_results"][0]["rationale"] == ["rule.chest_pain", "floor"]
    item = next(i for i in api.get("/escalations/clinician", headers=hs).json()
                if i["id"] == str(esc))  # fmt: skip
    assert item["triage"]["urgency"] == "urgent"


@pytest.mark.safety
@pytest.mark.parametrize("role", ["front_desk", "admin"])
def test_only_a_clinician_reads_assigns_or_closes(
    api,
    conn,
    factory,
    worker_conn,
    su,
    role,  # noqa: ANN001
) -> None:
    chat, _ = create_conversation(conn, "en")
    esc = _esc(worker_conn, chat.ref, "emergency", ["chest_pain"])
    before = _snapshot(su, esc)
    _, hs = _hs(factory, role)
    assert api.get("/escalations/clinician", headers=hs).status_code == 403
    assert api.get("/escalations/assigned/count", headers=hs).status_code == 403
    assert api.get(f"/escalations/{esc}/view", headers=hs).status_code == 403
    assert api.post(f"/escalations/{esc}/assign", headers=hs, json={}).status_code == 403
    r = api.post(f"/escalations/{esc}/resolve", headers=hs, json={"reason": "seen and safe"})
    assert r.status_code == 403
    assert api.get("/escalations/clinician").status_code == 401
    assert su.execute("SELECT is_open FROM escalation_status WHERE id = %s",
                      (esc,)).fetchone()[0] is True  # fmt: skip
    assert _snapshot(su, esc) == before


# Owner-approved rule-7 change (A-12, 2026-12-23, ADR 0035 §5): a nurse VIEWS escalations and
# ASSIGNS them to a named clinician; every "nurse cannot close" check is kept exactly as before.
@pytest.mark.safety
def test_a_nurse_reads_and_assigns_but_never_closes(api, conn, factory, worker_conn, su) -> None:  # noqa: ANN001
    chat, _ = create_conversation(conn, "en")
    esc = _esc(worker_conn, chat.ref, "emergency", ["chest_pain"])
    before = _snapshot(su, esc)
    target, _ = _hs(factory, "clinician")
    _, hs = _hs(factory, "nurse")
    assert any(i["id"] == str(esc) for i in
               api.get("/escalations/clinician", headers=hs).json())  # fmt: skip
    assert api.get(f"/escalations/{esc}/view", headers=hs).status_code == 200
    assert api.get("/escalations/assigned/count", headers=hs).status_code == 403
    # "assign to me" is a clinician's only; a nurse names a clinician
    r = api.post(f"/escalations/{esc}/assign", headers=hs, json={})
    assert r.status_code == 422 and r.json()["detail"] == "assignee_required"
    r = api.post(f"/escalations/{esc}/assign", headers=hs, json={"assignee_id": str(target.id)})
    assert r.status_code == 200, r.text
    nurse_self = api.get("/auth/me", headers=hs).json()["id"]
    r = api.post(f"/escalations/{esc}/assign", headers=hs, json={"assignee_id": nurse_self})
    assert r.status_code == 422  # never assigned to a non-clinician
    # the "nurse cannot close" checks, unchanged
    r = api.post(f"/escalations/{esc}/resolve", headers=hs, json={"reason": "seen and safe"})
    assert r.status_code == 403
    assert su.execute("SELECT is_open FROM escalation_status WHERE id = %s",
                      (esc,)).fetchone()[0] is True  # fmt: skip
    assert _snapshot(su, esc) == before


def test_assign_to_me_badge_count_and_front_desk_named_assignment(
    api,
    conn,
    factory,
    worker_conn,
    su,  # noqa: ANN001
) -> None:
    chat, _ = create_conversation(conn, "en")
    a = _esc(worker_conn, chat.ref, "emergency", ["stroke.speech"])
    b = _esc(worker_conn, chat.ref, "urgent", ["palpitations"])
    me, hs = _hs(factory, "clinician")
    other, hs_other = _hs(factory, "clinician")
    fd, hs_fd = _hs(factory, "front_desk")
    assert api.get("/escalations/assigned/count", headers=hs).json() == {"count": 0}
    # the clinician takes A ("assign to me")
    r = api.post(f"/escalations/{a}/assign", headers=hs, json={})
    assert r.status_code == 200 and r.json()["assignee_id"] == str(me.id)
    # front desk names a clinician for B (optional clinician id on the H17-C2 action)
    picker = api.get("/escalations/clinicians", headers=hs_fd).json()
    assert str(me.id) in {c["id"] for c in picker}
    r = api.post(f"/frontdesk/escalations/{b}/actions", headers=hs_fd,
                 json={"action": "assign_clinician", "clinician_id": str(me.id)})  # fmt: skip
    assert r.status_code == 200 and r.json()["acknowledged"] is True
    assert api.get("/escalations/assigned/count", headers=hs).json() == {"count": 2}
    mine = [i for i in api.get("/escalations/clinician", headers=hs).json() if i["assigned_to_me"]]
    assert {i["id"] for i in mine} >= {str(a), str(b)}
    # the latest assignment wins: B re-assigned to the other clinician
    api.post(f"/escalations/{b}/assign", headers=hs, json={"assignee_id": str(other.id)})
    assert api.get("/escalations/assigned/count", headers=hs).json() == {"count": 1}
    assert api.get("/escalations/assigned/count", headers=hs_other).json() == {"count": 1}
    item = next(i for i in api.get("/escalations/clinician", headers=hs).json()
                if i["id"] == str(b))  # fmt: skip
    assert item["assignee"]["id"] == str(other.id) and item["assigned_to_me"] is False
    # only an active clinician can be named; a non-assign action cannot name anyone
    bad = api.post(f"/frontdesk/escalations/{b}/actions", headers=hs_fd,
                   json={"action": "assign_clinician", "clinician_id": str(fd.id)})  # fmt: skip
    assert bad.status_code == 422
    bad = api.post(f"/frontdesk/escalations/{b}/actions", headers=hs_fd,
                   json={"action": "call_patient", "clinician_id": str(me.id)})  # fmt: skip
    assert bad.status_code == 422
    bad = api.post(f"/escalations/{b}/assign", headers=hs, json={"assignee_id": str(uuid.uuid4())})
    assert bad.status_code == 422
    # audited, append-only
    n = su.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'escalation.alert_action' "
        "AND entity_id = %s AND details ? 'assignee_id'",
        (str(b),),
    ).fetchone()[0]
    assert n == 2
    with pytest.raises(psycopg.Error):
        su.execute("UPDATE alert_actions SET assignee_id = NULL WHERE escalation_id = %s", (b,))
    # a closed escalation leaves the badge and cannot be assigned
    api.post(f"/escalations/{a}/resolve", headers=hs, json={"reason": "reviewed by phone"})
    assert api.get("/escalations/assigned/count", headers=hs).json() == {"count": 0}
    assert api.post(f"/escalations/{a}/assign", headers=hs, json={}).status_code == 409


@pytest.mark.safety
def test_closing_one_escalation_lowers_the_floor_only_by_that_escalation(
    api,
    conn,
    factory,
    worker_conn,
    su,  # noqa: ANN001
) -> None:
    chat, _ = create_conversation(conn, "en")
    emerg = _esc(worker_conn, chat.ref, "emergency", ["stroke.face"])
    urgent = _esc(worker_conn, chat.ref, "urgent", ["palpitations"])
    before = _snapshot(su, emerg)
    me, hs = _hs(factory, "clinician")
    floor = lambda: su.execute("SELECT triage_floor(%s, NULL)", (chat.ref,)).fetchone()[0]  # noqa: E731
    assert floor() == "emergency"
    r = api.post(f"/escalations/{emerg}/resolve", headers=hs,
                 json={"reason": "seen in clinic, stroke excluded"})  # fmt: skip
    assert r.status_code == 200
    rid = r.json()["resolution_id"]
    # the floor now comes from the OTHER open escalation: urgent, not routine
    assert floor() == "urgent"
    item = next(i for i in api.get("/escalations/clinician", headers=hs).json()
                if i["id"] == str(urgent))  # fmt: skip
    assert item["floor"] == "urgent"
    assert str(emerg) not in {i["id"] for i in api.get("/escalations/clinician", headers=hs).json()}
    # the emergency row still exists, unchanged; the resolution is a new row + an audit entry
    assert _snapshot(su, emerg) == before
    res = su.execute("SELECT escalation_id, resolved_by, reason FROM escalation_resolutions "
                     "WHERE id = %s", (rid,)).fetchone()  # fmt: skip
    assert res == (emerg, me.id, "seen in clinic, stroke excluded")
    n = su.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'escalation.resolved' "
        "AND entity_id = %s AND actor_id = %s",
        (str(emerg), str(me.id)),
    ).fetchone()[0]
    assert n == 1
    view = api.get(f"/escalations/{emerg}/view", headers=hs).json()
    assert (
        view["is_open"] is False and view["resolution_reason"] == "seen in clinic, stroke excluded"
    )
    assert {(x["id"], x["is_open"]) for x in view["conversation_escalations"]} == {
        (str(emerg), False), (str(urgent), True)}  # fmt: skip
    # a second close is refused; the triage floor trigger still refuses below urgent
    again = api.post(f"/escalations/{emerg}/resolve", headers=hs, json={"reason": "again"})
    assert again.status_code == 409
    tid = su.execute(
        "INSERT INTO triage_results (intake_ref, urgency, rationale, origin, model_id, "
        "prompt_version) VALUES (%s, 'routine', 'x', 'ai', 'm', 'p') RETURNING id",
        (chat.ref,),
    ).fetchone()[0]
    with pytest.raises(psycopg.Error, match="floor"):
        conn.execute("SELECT confirm_triage(%s, 'routine', %s)", (tid, me.token))
