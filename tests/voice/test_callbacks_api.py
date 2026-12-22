"""Front desk, owner items 5-6 (2026-12-22, ADR 0030 §5) through the API on Postgres: a call
that asked for staff is in the Live queue and Live chats at once, marked "waiting for staff",
with its live transcript ("[unclear audio]" rows flagged for staff); the Callback queue lists
keypad call-me-back requests and calls staff could not take (phone, time, reason, language,
transcript link; emergencies first then oldest; no name or clinical text), outcomes are
append-only and audited, front-desk role only. Synthetic data; no model is called."""

from __future__ import annotations

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.voice.brain import VoiceBrain
from tests.chat.fixtures import fake_models


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _call(conn, language: str = "en") -> VoiceBrain:  # noqa: ANN001
    conv, _ = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, fake_models())
    b.consent(True, "key", language)
    return b


def test_item5_staff_request_waits_for_staff_in_queue_and_live_chats(
    api,
    conn,  # noqa: ANN001
    factory,
) -> None:  # noqa: ANN001
    b = _call(conn)
    b.unclear("It's a very good thing.", "en", ["no_speech"])
    b.listen("I need to talk to someone")
    b.request_staff("key", "en")
    hs = {"Authorization": f"Bearer {factory.user('front_desk').token}"}
    cid = str(b.conv.id)
    q = api.get("/frontdesk/queue", headers=hs).json()
    item = next(i for i in q if i.get("conversation_id") == cid)
    assert item["kind"] == "voice_staff_requested" and item["waiting_staff"] is True
    assert item["channel"] == "voice"
    # the H17-C3 order is untouched: escalations first, the call is marked, not moved
    n_esc = sum(1 for i in q if i["kind"] == "escalation")
    assert q.index(item) >= n_esc
    chats = api.get("/frontdesk/conversations", headers=hs).json()
    c = next(x for x in chats if x["id"] == cid)
    assert c["waiting_staff"] is True and c["needs_staff"] is True
    view = api.get(f"/frontdesk/conversations/{cid}", headers=hs).json()
    patient = [m for m in view["messages"] if m["role"] == "patient"]
    assert patient[0]["unclear"] is True and "unclear" not in patient[1]
    # taken over -> no longer waiting
    api.post(f"/frontdesk/conversations/{cid}/takeover", headers=hs)
    c = next(x for x in api.get("/frontdesk/conversations", headers=hs).json() if x["id"] == cid)
    assert c["waiting_staff"] is False


def test_item6_callback_queue_order_fields_outcomes_and_audit(
    api,
    conn,
    factory,
    su,  # noqa: ANN001
    world,
) -> None:  # noqa: ANN001
    hs = {"Authorization": f"Bearer {factory.user('front_desk').token}"}
    a = _call(conn, "ur")
    a.keypad_choice("book", "ur")  # keypad "call me back"
    b = _call(conn)
    b.staff_missed("voice.hung_up_waiting")
    c = _call(conn)
    c.partial("I have crushing chest pain", "en")  # open emergency on this call
    c.keypad_menu("en", "staff_unavailable")
    items = [i for i in api.get("/frontdesk/callbacks", headers=hs).json()
             if i["conversation_id"] in {str(x.conv.id) for x in (a, b, c)}]  # fmt: skip
    assert [i["conversation_id"] for i in items] == [str(c.conv.id), str(a.conv.id),
                                                     str(b.conv.id)]  # fmt: skip
    assert items[0]["urgency"] == "emergency" and items[0]["reason"] == "staff_unavailable"
    assert items[1]["reason"] == "book" and items[1]["language"] == "ur"
    assert items[2]["reason"] == "hung_up_waiting" and items[2]["status"] == "open"
    assert set(items[0]) == {
        "id",
        "created_at",
        "urgency",
        "reason",
        "language",
        "phone",
        "conversation_id",
        "patient_id",  # an id only (for the lookup link, ADR 0030 §8)
        "status",
        "status_at",
    }  # minimal: no name/text
    aid = items[1]["id"]
    r = api.post(f"/frontdesk/callbacks/{aid}/outcome", headers=hs, json={"outcome": "no_answer"})
    assert r.status_code == 200
    api.post(f"/frontdesk/callbacks/{aid}/outcome", headers=hs, json={"outcome": "done"})
    ids = [i["id"] for i in api.get("/frontdesk/callbacks", headers=hs).json()]
    assert aid not in ids
    done = api.get("/frontdesk/callbacks?include_done=true", headers=hs).json()
    assert next(i for i in done if i["id"] == aid)["status"] == "done"
    n = su.execute("SELECT count(*) FROM audit_log WHERE action = 'frontdesk.callback_outcome' "
                   "AND entity_id = %s", (aid,)).fetchone()[0]  # fmt: skip
    assert n == 2
    with pytest.raises(psycopg.Error):
        su.execute("UPDATE callback_outcomes SET outcome = 'done' WHERE alert_id = %s", (aid,))
    bad = api.post(f"/frontdesk/callbacks/{aid}/outcome", headers=hs, json={"outcome": "closed"})
    assert bad.status_code == 422


@pytest.mark.parametrize("role", ["admin", "clinician", "nurse"])
def test_item6_callback_queue_is_front_desk_only(api, factory, role) -> None:  # noqa: ANN001
    hs = {"Authorization": f"Bearer {factory.user(role).token}"}
    assert api.get("/frontdesk/callbacks", headers=hs).status_code == 403
    r = api.post("/frontdesk/callbacks/00000000-0000-0000-0000-000000000000/outcome",
                 headers=hs, json={"outcome": "done"})  # fmt: skip
    assert r.status_code == 403
    assert api.get("/frontdesk/callbacks").status_code == 401
