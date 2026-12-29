"""Triage visibility for the front desk (owner 2026-12-23, ADR 0037). After a nurse confirms a
triage level:
- Live queue: every item of that conversation carries the level badge (confirmed, else proposed);
  after the escalations the queue is ordered by that level (an item's urgency is raised to its
  level, never lowered; confirmed before proposed); H17-C3 (escalations pinned, the rest sorted
  by urgency) still holds;
- Live chats: the level and whether it is confirmed;
- Patient lookup (verified patient): the latest CONFIRMED level only, never a proposed one.
Synthetic data; fake models."""

from __future__ import annotations

import hashlib

from tests.chat.fixtures import FakeIntent, fake_models
from tests.chat.test_chat_api import _start
from tests.chat.test_phase8 import _intake

RANK = {"emergency": 0, "urgent": 1, "review": 2, "info": 3}
STATUS = {True: 0, False: 1, None: 2}
REASON = "pain settled, seen yesterday, phone review fine"


def _h(actor) -> dict:  # noqa: ANN001
    return {"Authorization": f"Bearer {actor.token}"}


def _triaged_chat(api, su) -> tuple[str, str, str]:  # noqa: ANN001
    """A chat with a "soon" proposed triage (severe for 1-3 days: nothing escalated, T-a) and
    a front-desk 'info' alert of the same chat."""
    body, h = _start(api, fake_models(intent=FakeIntent("report_symptoms")))
    _intake(api, h, "2")
    ref = su.execute("SELECT ref FROM chat_conversations WHERE id = %s", (body["id"],)).fetchone()[
        0
    ]
    tid = su.execute("SELECT id FROM triage_results WHERE intake_ref = %s", (ref,)).fetchone()[0]
    su.execute(
        "INSERT INTO staff_alerts (kind, audience, severity, reason_codes, session_ref_sha256) "
        "VALUES ('chat_human_requested', 'front_desk', 'info', '{t.triage_vis}', %s)",
        (hashlib.sha256(ref.encode()).hexdigest(),),
    )
    return body["id"], str(tid), ref


def _mine(q: list, cid: str) -> list:
    return [i for i in q if i.get("conversation_id") == cid]


def _assert_order(q: list) -> None:
    kinds = [i["kind"] for i in q]
    n_esc = kinds.count("escalation")
    assert kinds[:n_esc] == ["escalation"] * n_esc  # escalations first (H17-C3)
    rest = [(RANK[i["urgency"]], STATUS[i.get("triage_confirmed")]) for i in q[n_esc:]]
    assert rest == sorted(rest)  # then level (urgency), confirmed before proposed


def test_queue_badge_raise_and_order_before_and_after_the_nurse_confirms(
    api, chat_templates, su, factory
) -> None:
    cid, tid, _ref = _triaged_chat(api, su)
    fd, nurse = factory.user("front_desk"), factory.user("nurse")
    q = api.get("/frontdesk/queue", headers=_h(fd)).json()
    _assert_order(q)
    mine = {i["kind"]: i for i in _mine(q, cid)}
    assert set(mine) == {"triage", "chat_human_requested"}
    for i in mine.values():
        assert (i["triage_level"], i["triage_confirmed"]) == ("soon", False)  # proposed
    assert mine["chat_human_requested"]["urgency"] == "review"  # soon: raised from info

    r = api.post(f"/triage/{tid}/confirm", json={"urgency": "urgent", "reason": REASON},
                 headers=_h(nurse))  # fmt: skip
    assert r.status_code == 200, r.text
    q = api.get("/frontdesk/queue", headers=_h(fd)).json()
    _assert_order(q)
    mine = {i["kind"]: i for i in _mine(q, cid)}
    for i in mine.values():
        assert (i["triage_level"], i["triage_confirmed"]) == ("urgent", True)  # nurse's level
    assert mine["triage"]["confirmed"] is True  # the older field is kept
    assert mine["chat_human_requested"]["urgency"] == "urgent"  # raised with the level


def test_queue_never_lowers_an_items_own_urgency(api, chat_templates, su, factory) -> None:
    cid, tid, ref = _triaged_chat(api, su)
    su.execute(
        "INSERT INTO staff_alerts (kind, audience, severity, reason_codes, session_ref_sha256) "
        "VALUES ('voice_staff_requested', 'front_desk', 'emergency', '{t.triage_vis}', %s)",
        (hashlib.sha256(ref.encode()).hexdigest(),),
    )
    nurse, fd = factory.user("nurse"), factory.user("front_desk")
    api.post(f"/triage/{tid}/confirm", json={"urgency": "routine", "reason": REASON},
             headers=_h(nurse))  # fmt: skip
    q = api.get("/frontdesk/queue", headers=_h(fd)).json()
    alert = next(i for i in _mine(q, cid) if i["kind"] == "voice_staff_requested")
    assert alert["urgency"] == "emergency" and alert["triage_level"] == "routine"
    _assert_order(q)


def test_queue_escalation_items_carry_the_badge_and_stay_pinned(
    api, chat_templates, su, factory
) -> None:
    cid, tid, ref = _triaged_chat(api, su)
    su.execute(
        "INSERT INTO escalations (channel, source, severity, reason_codes, raised_by_service, "
        "conversation_ref) VALUES ('chat', 'rules', 'review', '{t.triage_vis}', 'tests', %s)",
        (ref,),
    )
    q = api.get("/frontdesk/queue", headers=_h(factory.user("front_desk"))).json()
    esc = next(i for i in _mine(q, cid) if i["kind"] == "escalation")
    assert esc["triage_level"] == "soon" and esc["urgency"] == "review"  # severity unchanged
    _assert_order(q)


def test_live_chats_show_the_confirmed_level(api, chat_templates, su, factory) -> None:
    cid, tid, _ref = _triaged_chat(api, su)
    fd = factory.user("front_desk")

    def row() -> dict:
        convs = api.get("/frontdesk/conversations", headers=_h(fd)).json()
        return next(c for c in convs if c["id"] == cid)

    assert (row()["triage"], row()["triage_confirmed"]) == ("soon", False)
    api.post(f"/triage/{tid}/confirm", json={"urgency": "soon"},
             headers=_h(factory.user("nurse")))  # fmt: skip
    assert (row()["triage"], row()["triage_confirmed"]) == ("soon", True)


def test_patient_lookup_shows_only_the_confirmed_level(api, su, factory) -> None:
    pid = factory.patient()
    nurse, fd = factory.user("nurse"), factory.user("front_desk")

    def draft(level: str) -> str:
        return str(
            su.execute(
                "INSERT INTO triage_results (patient_id, urgency, rationale, origin, created_by) "
                "VALUES (%s, %s, 'synthetic', 'staff', %s) RETURNING id",
                (pid, level, nurse.id),
            ).fetchone()[0]
        )

    view = api.get(f"/frontdesk/lookup/{pid}", headers=_h(fd)).json()
    assert view["triage"] is None
    first = draft("urgent")
    assert api.get(f"/frontdesk/lookup/{pid}", headers=_h(fd)).json()["triage"] is None  # proposed
    r = api.post(f"/triage/{first}/confirm", json={"urgency": "urgent"}, headers=_h(nurse))
    assert r.status_code == 200, r.text
    tri = api.get(f"/frontdesk/lookup/{pid}", headers=_h(fd)).json()["triage"]
    assert tri["level"] == "urgent" and tri["confirmed_at"]
    draft("emergency")  # a newer PROPOSED level never shows to the front desk
    assert api.get(f"/frontdesk/lookup/{pid}", headers=_h(fd)).json()["triage"]["level"] == (
        "urgent"
    )
    assert su.execute(
        "SELECT details->>'triage_shown' FROM audit_log WHERE action = 'frontdesk.patient_viewed' "
        "AND patient_id = %s ORDER BY occurred_at DESC LIMIT 1",
        (pid,),
    ).fetchone() == ("true",)
