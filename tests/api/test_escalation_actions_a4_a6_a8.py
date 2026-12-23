"""Owner items A-8 / A-4 / A-6 (manual testing 2026-12-23) through the API on Postgres.

A-8: only a clinician assigns (to me / to another active clinician) and closes with a written
reason; closing writes a new resolution row + audit entry, the escalation row is unchanged.
A-4: the front desk's "assign clinician" names a clinician (or "Any clinician") and applies to
every OPEN escalation of that conversation, one append-only row + audit entry each; the front
desk can never close. A-6: most severe first, then NEWEST first; filters for date range, channel,
verified, assigned-to. Synthetic data; no model is called."""

from __future__ import annotations

import datetime as dt
import uuid

import psycopg
import pytest

from services.chat.engine import create_conversation


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _esc(worker_conn, ref, severity, codes, patient_id=None, channel="chat", raised_at=None):  # noqa: ANN001, ANN201, E501
    if raised_at is None:
        return worker_conn.execute(
            "INSERT INTO escalations (patient_id, conversation_ref, channel, source, severity, "
            "reason_codes, raised_by_service) VALUES (%s, %s, %s, 'rules', %s, %s, "
            "'turn_engine') RETURNING id",
            (patient_id, ref, channel, severity, codes),
        ).fetchone()[0]
    return worker_conn.execute(
        "INSERT INTO escalations (patient_id, conversation_ref, channel, source, severity, "
        "reason_codes, raised_by_service, raised_at) VALUES (%s, %s, %s, 'rules', %s, %s, "
        "'turn_engine', %s) RETURNING id",
        (patient_id, ref, channel, severity, codes, raised_at),
    ).fetchone()[0]


def _hs(factory, role: str):  # noqa: ANN001, ANN202
    a = factory.user(role)
    return a, {"Authorization": f"Bearer {a.token}"}


def _snapshot(su, esc):  # noqa: ANN001, ANN202
    return su.execute("SELECT to_jsonb(e) FROM escalations e WHERE id = %s", (esc,)).fetchone()


def _item(api, hs, esc, **params):  # noqa: ANN001, ANN202
    items = api.get("/escalations/clinician", headers=hs, params=params).json()
    return next((i for i in items if i["id"] == str(esc)), None)


# -- A-8: role checks ---------------------------------------------------------------------------
@pytest.mark.parametrize("role", ["front_desk", "admin"])  # nurse: A-12, see the safety test
def test_a8_non_clinicians_cannot_assign_or_close(
    api, conn, factory, worker_conn, su, role
) -> None:  # noqa: ANN001, E501
    chat, _ = create_conversation(conn, "en")
    esc = _esc(worker_conn, chat.ref, "urgent", ["palpitations"])
    target, _ = _hs(factory, "clinician")
    before = _snapshot(su, esc)
    _, hs = _hs(factory, role)
    assert api.post(f"/escalations/{esc}/assign", headers=hs, json={}).status_code == 403
    r = api.post(f"/escalations/{esc}/assign", headers=hs, json={"assignee_id": str(target.id)})
    assert r.status_code == 403
    r = api.post(f"/escalations/{esc}/resolve", headers=hs, json={"reason": "looked fine"})
    assert r.status_code == 403
    assert su.execute("SELECT count(*) FROM alert_actions WHERE escalation_id = %s",
                      (esc,)).fetchone()[0] == 0  # fmt: skip
    assert su.execute("SELECT count(*) FROM escalation_resolutions WHERE escalation_id = %s",
                      (esc,)).fetchone()[0] == 0  # fmt: skip
    assert _snapshot(su, esc) == before


def test_a8_clinician_assigns_to_me_to_another_and_closes(
    api, conn, factory, worker_conn, su
) -> None:  # noqa: ANN001, E501
    chat, _ = create_conversation(conn, "en")
    esc = _esc(worker_conn, chat.ref, "emergency", ["chest_pain"])
    before = _snapshot(su, esc)
    me, hs = _hs(factory, "clinician")
    other, _ = _hs(factory, "clinician")
    nurse, _ = _hs(factory, "nurse")
    # the picker lists active clinicians only
    picker = {c["id"] for c in api.get("/escalations/clinicians", headers=hs).json()}
    assert {str(me.id), str(other.id)} <= picker and str(nurse.id) not in picker
    # assign to me
    r = api.post(f"/escalations/{esc}/assign", headers=hs, json={})
    assert r.status_code == 200 and r.json()["assignee_id"] == str(me.id)
    assert _item(api, hs, esc)["assigned_to_me"] is True
    # assign to another active clinician
    r = api.post(f"/escalations/{esc}/assign", headers=hs, json={"assignee_id": str(other.id)})
    assert r.status_code == 200
    it = _item(api, hs, esc)
    assert it["assignee"]["id"] == str(other.id) and it["assigned_to_me"] is False
    # the target must be an active clinician: a nurse, an unknown id, a deactivated clinician
    for bad in (nurse.id, uuid.uuid4()):
        r = api.post(f"/escalations/{esc}/assign", headers=hs, json={"assignee_id": str(bad)})
        assert r.status_code == 422
    gone, _ = _hs(factory, "clinician")
    su.execute("UPDATE users SET is_active = false WHERE id = %s", (gone.id,))
    r = api.post(f"/escalations/{esc}/assign", headers=hs, json={"assignee_id": str(gone.id)})
    assert r.status_code == 422
    assert str(gone.id) not in {c["id"] for c in api.get("/escalations/clinicians",
                                                          headers=hs).json()}  # fmt: skip
    # close with a reason: a new row + audit entry; the escalation row is unchanged
    assert api.post(f"/escalations/{esc}/resolve", headers=hs,
                    json={"reason": "  "}).status_code == 422  # fmt: skip
    r = api.post(f"/escalations/{esc}/resolve", headers=hs, json={"reason": "called, safe"})
    assert r.status_code == 200
    assert su.execute("SELECT count(*) FROM escalation_resolutions WHERE escalation_id = %s",
                      (esc,)).fetchone()[0] == 1  # fmt: skip
    assert su.execute("SELECT count(*) FROM audit_log WHERE action = 'escalation.resolved' "
                      "AND entity_id = %s", (str(esc),)).fetchone()[0] == 1  # fmt: skip
    assert _snapshot(su, esc) == before
    assert _item(api, hs, esc) is None


# -- A-4: front desk assignment ------------------------------------------------------------------
@pytest.mark.safety
def test_a4_front_desk_assignment_applies_to_all_open_escalations_of_the_conversation(
    api, conn, factory, worker_conn, su  # noqa: ANN001
) -> None:  # fmt: skip
    chat, _ = create_conversation(conn, "en")
    other_chat, _ = create_conversation(conn, "en")
    a = _esc(worker_conn, chat.ref, "emergency", ["stroke.face"])
    b = _esc(worker_conn, chat.ref, "urgent", ["palpitations"])
    closed = _esc(worker_conn, chat.ref, "review", ["cough"])
    elsewhere = _esc(worker_conn, other_chat.ref, "urgent", ["palpitations"])
    doc, hs_doc = _hs(factory, "clinician")
    _, hs_fd = _hs(factory, "front_desk")
    api.post(f"/escalations/{closed}/resolve", headers=hs_doc, json={"reason": "seen"})
    snaps = {e: _snapshot(su, e) for e in (a, b, closed, elsewhere)}
    assert api.get("/escalations/clinicians", headers=hs_fd).status_code == 200
    r = api.post(f"/frontdesk/escalations/{a}/actions", headers=hs_fd,
                 json={"action": "assign_clinician", "clinician_id": str(doc.id)})  # fmt: skip
    assert r.status_code == 200
    assert set(r.json()["escalation_ids"]) == {str(a), str(b)}
    # shown in "Assigned to", in "assigned to me" and in the badge
    for e in (a, b):
        it = _item(api, hs_doc, e)
        assert it["assignee"]["id"] == str(doc.id) and it["assigned_to_me"] is True
    assert _item(api, hs_doc, elsewhere)["assignee"] is None
    assert api.get("/escalations/assigned/count", headers=hs_doc).json() == {"count": 2}
    # one append-only row + one audit entry per escalation; never on the closed or other one
    for e, n in ((a, 1), (b, 1), (closed, 0), (elsewhere, 0)):
        assert su.execute("SELECT count(*) FROM alert_actions WHERE escalation_id = %s "
                          "AND assignee_id = %s", (e, doc.id)).fetchone()[0] == n  # fmt: skip
        assert (
            su.execute(
                "SELECT count(*) FROM audit_log WHERE action = 'escalation.alert_action' "
                "AND entity_id = %s AND details->>'assignee_id' = %s",
                (str(e), str(doc.id)),
            ).fetchone()[0]
            == n
        )
    # the front desk never closes; nothing about any escalation row changed
    r = api.post(f"/escalations/{a}/resolve", headers=hs_fd, json={"reason": "handled"})
    assert r.status_code == 403
    assert {e: _snapshot(su, e) for e in snaps} == snaps
    assert su.execute("SELECT is_open FROM escalation_status WHERE id = %s",
                      (a,)).fetchone()[0] is True  # fmt: skip


def test_a4_any_clinician(api, conn, factory, worker_conn, su) -> None:  # noqa: ANN001
    chat, _ = create_conversation(conn, "en")
    a = _esc(worker_conn, chat.ref, "urgent", ["palpitations"])
    b = _esc(worker_conn, chat.ref, "review", ["cough"])
    doc, hs_doc = _hs(factory, "clinician")
    _, hs_fd = _hs(factory, "front_desk")
    r = api.post(f"/frontdesk/escalations/{b}/actions", headers=hs_fd,
                 json={"action": "assign_clinician"})  # fmt: skip
    assert r.status_code == 200 and set(r.json()["escalation_ids"]) == {str(a), str(b)}
    for e in (a, b):
        it = _item(api, hs_doc, e)
        assert it["assignee"] is None and it["any_clinician"] is True
        assert it["assigned_to_me"] is False
    # appears among "unassigned" (no clinician named), not in my badge
    assert _item(api, hs_doc, a, assigned="unassigned") is not None
    assert api.get("/escalations/assigned/count", headers=hs_doc).json() == {"count": 0}
    n = su.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'escalation.alert_action' "
        "AND entity_id IN (%s, %s) AND details ? 'assignee_id' "
        "AND details->'assignee_id' = 'null'::jsonb",
        (str(a), str(b)),
    ).fetchone()[0]
    assert n == 2
    # a clinician taking it replaces "Any clinician"
    api.post(f"/escalations/{a}/assign", headers=hs_doc, json={})
    it = _item(api, hs_doc, a)
    assert it["assigned_to_me"] is True and it["any_clinician"] is False


def test_a4_banner_actions_other_than_assign_touch_only_that_escalation(
    api, conn, factory, worker_conn, su  # noqa: ANN001
) -> None:  # fmt: skip
    chat, _ = create_conversation(conn, "en")
    a = _esc(worker_conn, chat.ref, "urgent", ["palpitations"])
    b = _esc(worker_conn, chat.ref, "review", ["cough"])
    _, hs_fd = _hs(factory, "front_desk")
    r = api.post(f"/frontdesk/escalations/{a}/actions", headers=hs_fd,
                 json={"action": "call_patient"})  # fmt: skip
    assert r.status_code == 200 and r.json()["escalation_ids"] == [str(a)]
    assert su.execute("SELECT count(*) FROM alert_actions WHERE escalation_id = %s",
                      (b,)).fetchone()[0] == 0  # fmt: skip


# -- A-6: order and filters ----------------------------------------------------------------------
def test_a6_order_severity_then_newest(api, conn, factory, worker_conn) -> None:  # noqa: ANN001
    chat, _ = create_conversation(conn, "en")
    now = dt.datetime.now(dt.UTC)
    old_u = _esc(worker_conn, chat.ref, "urgent", ["x.a"], raised_at=now - dt.timedelta(hours=3))
    new_u = _esc(worker_conn, chat.ref, "urgent", ["x.b"], raised_at=now - dt.timedelta(hours=1))
    em = _esc(worker_conn, chat.ref, "emergency", ["x.c"], raised_at=now - dt.timedelta(hours=5))
    rv = _esc(worker_conn, chat.ref, "review", ["x.d"], raised_at=now)
    _, hs = _hs(factory, "clinician")
    items = api.get("/escalations/clinician", headers=hs).json()
    rank = {"emergency": 0, "urgent": 1, "review": 2}
    keys = [(rank[i["severity"]], -dt.datetime.fromisoformat(i["raised_at"]).timestamp())
            for i in items]  # fmt: skip
    assert keys == sorted(keys)
    ids = [i["id"] for i in items]
    mine = [ids.index(str(e)) for e in (em, new_u, old_u, rv)]
    assert mine == sorted(mine)


def test_a6_filters(api, conn, factory, worker_conn) -> None:  # noqa: ANN001
    chat, _ = create_conversation(conn, "en")
    call, _ = create_conversation(conn, "ur", channel="voice")
    pid = factory.patient()
    tz = dt.timezone(dt.timedelta(hours=5))
    day1 = dt.datetime(2031, 5, 10, 9, 0, tzinfo=tz)
    e_chat = _esc(worker_conn, chat.ref, "urgent", ["f.a"], raised_at=day1)
    e_call = _esc(worker_conn, call.ref, "urgent", ["f.b"], channel="voice",
                  raised_at=day1 + dt.timedelta(days=1))  # fmt: skip
    e_ver = _esc(worker_conn, None, "review", ["f.c"], patient_id=pid, channel="phone",
                 raised_at=day1 + dt.timedelta(days=2))  # fmt: skip
    me, hs = _hs(factory, "clinician")
    other, _ = _hs(factory, "clinician")
    api.post(f"/escalations/{e_chat}/assign", headers=hs, json={})
    api.post(f"/escalations/{e_call}/assign", headers=hs, json={"assignee_id": str(other.id)})
    ours = {str(e_chat), str(e_call), str(e_ver)}

    def ids(**p: str) -> set[str]:
        r = api.get("/escalations/clinician", headers=hs, params=p)
        assert r.status_code == 200, r.text
        return {i["id"] for i in r.json()} & ours

    # date range (inclusive, clinic local date)
    assert ids(date_from="2031-05-11") == {str(e_call), str(e_ver)}
    assert ids(date_to="2031-05-11") == {str(e_chat), str(e_call)}
    assert ids(date_from="2031-05-11", date_to="2031-05-11") == {str(e_call)}
    # channel
    assert ids(channel="voice") == {str(e_call)}
    assert ids(channel="chat") == {str(e_chat)}
    assert ids(channel="phone") == {str(e_ver)}
    assert api.get("/escalations/clinician", headers=hs,
                   params={"channel": "pigeon"}).status_code == 422  # fmt: skip
    # verified / unverified
    assert ids(verified="true") == {str(e_ver)}
    assert ids(verified="false") == {str(e_chat), str(e_call)}
    # assigned to
    assert ids(assigned="me") == {str(e_chat)}
    assert ids(assigned=str(other.id)) == {str(e_call)}
    assert ids(assigned="unassigned") == {str(e_ver)}
    assert api.get("/escalations/clinician", headers=hs,
                   params={"assigned": "someone"}).status_code == 422  # fmt: skip
    # combined
    assert ids(verified="false", assigned="me", date_to="2031-05-10") == {str(e_chat)}
    assert me.id  # the signed-in clinician
