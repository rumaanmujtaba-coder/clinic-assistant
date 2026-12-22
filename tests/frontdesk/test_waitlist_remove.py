"""Front desk removes a patient from the waitlist (owner item, 2026-12-22) on Postgres: the reason
is required and staff-only (never in the SMS, never in the audit log), the removal is audited,
a live offer passes to the next person, and the patient is told by the approved SMS through the
outbound gate; if the gate refuses, the removal stands and the front desk is alerted.
Synthetic data only; no model is called."""

from __future__ import annotations

import datetime as dt
import os

import psycopg
import pytest

from services.frontdesk import api as fd_api
from services.safety.pg import seed_catalog
from services.safety.templates.registry import TemplateError, load_catalog
from tests.frontdesk.fixtures import outbox_for

REASON = "Synthetic reason: duplicate entry booked by phone"


@pytest.fixture(scope="session")
def removed_template(settings, test_db, fd_templates) -> None:
    with psycopg.connect(
        **settings.conn_kwargs("superuser", test_db), autocommit=True,
        options="-c search_path=clinic",
    ) as su:  # fmt: skip
        approver = su.execute(
            "INSERT INTO users (username, password_hash, role, display_name) VALUES "
            "(%s, '$argon2id$v=19$m=65536,t=3,p=4$x$y', 'clinician', 'WL approver') RETURNING id",
            (f"wlapprover-{os.getpid()}",),
        ).fetchone()[0]
        try:
            seed_catalog(su, approver, {"waitlist.removed_sms": load_catalog()[
                "waitlist.removed_sms"]}, deploy_profile="test")  # fmt: skip
        except TemplateError:
            pass


def _h(factory, role: str = "front_desk") -> dict:  # noqa: ANN001
    return {"Authorization": f"Bearer {factory.user(role).token}"}


def _join(api, hs, world, i: int) -> str:  # noqa: ANN001
    day = (dt.date.today() + dt.timedelta(days=3)).isoformat()
    r = api.post("/frontdesk/waitlist", headers=hs, json={
        "patient_id": str(world.patients[i][0]), "specialty": world.specialty,
        "earliest": day, "latest": day})  # fmt: skip
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_remove_with_live_offer_passes_it_on_and_notifies_by_approved_sms(
    api,
    factory,
    world,
    su,
    removed_template,  # noqa: ANN001
) -> None:
    hs = _h(factory)
    book = {"patient_id": str(world.patients[0][0]), "slot_id": str(world.slots[0])}
    r = api.post("/frontdesk/appointments", headers=hs, json=book)
    appt = r.json()["appointment"]["id"]
    w1 = _join(api, hs, world, 1)
    _join(api, hs, world, 2)
    assert api.post(f"/frontdesk/appointments/{appt}/cancel", headers=hs).status_code == 200
    wl = {e["id"]: e for e in api.get("/frontdesk/waitlist", headers=hs).json()}
    assert wl[w1]["status"] == "offered"

    r = api.post(f"/frontdesk/waitlist/{w1}/remove", headers=hs, json={"reason": REASON})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "removed" and out["offer_withdrawn"] is True
    assert out["patient_notified"] is True and out["notify_reason_code"] is None
    # the offer passed to the next person
    wl = {e["patient_id"]: e for e in api.get("/frontdesk/waitlist", headers=hs).json()}
    assert str(world.patients[1][0]) not in wl
    nxt = wl[str(world.patients[2][0])]
    assert nxt["status"] == "offered" and nxt["offer"]["slot_id"] == str(world.slots[0])
    # the patient got the approved SMS, and it never carries the reason
    sms = [t for k, t in outbox_for(su, world.patients[1][2]) if k == "waitlist.removed_sms"]
    assert len(sms) == 1 and "no longer on the waiting list" in sms[0]
    assert "duplicate" not in sms[0].lower()
    # reason stored staff-only; audit carries its hash, never the text
    assert su.execute(
        "SELECT reason, actor_id IS NOT NULL FROM waitlist_removals WHERE waitlist_id = %s", (w1,)
    ).fetchone() == (REASON, True)
    details = su.execute(
        "SELECT details::text FROM audit_log WHERE action = 'frontdesk.waitlist_removed' "
        "AND entity_id = %s",
        (w1,),
    ).fetchone()[0]
    assert "reason_sha256" in details and "duplicate" not in details.lower()
    assert su.execute("SELECT status FROM waitlist WHERE id = %s", (w1,)).fetchone() == (
        "cancelled",
    )
    # a second removal of the same entry is refused (it is no longer live)
    again = api.post(f"/frontdesk/waitlist/{w1}/remove", headers=hs, json={"reason": REASON})
    assert again.status_code == 422


@pytest.mark.parametrize("reason", ["", "  ", "ab", "x" * 501])
def test_reason_is_required(api, factory, world, su, reason) -> None:  # noqa: ANN001
    hs = _h(factory)
    w = _join(api, hs, world, 3)
    r = api.post(f"/frontdesk/waitlist/{w}/remove", headers=hs, json={"reason": reason})
    assert r.status_code == 422
    assert su.execute("SELECT status FROM waitlist WHERE id = %s", (w,)).fetchone() == ("waiting",)
    assert api.post(f"/frontdesk/waitlist/{w}/remove", headers=hs, json={}).status_code == 422


def test_gate_refusal_keeps_the_removal_and_alerts_the_front_desk(
    api,
    factory,
    world,
    su,
    monkeypatch,  # noqa: ANN001
) -> None:
    monkeypatch.setattr(fd_api, "WAITLIST_REMOVED_SMS", "waitlist.not_an_approved_template")
    hs = _h(factory)
    w = _join(api, hs, world, 3)
    r = api.post(f"/frontdesk/waitlist/{w}/remove", headers=hs, json={"reason": REASON})
    assert r.status_code == 200, r.text
    assert r.json()["patient_notified"] is False and r.json()["notify_reason_code"]
    assert su.execute("SELECT status FROM waitlist WHERE id = %s", (w,)).fetchone() == (
        "cancelled",
    )
    assert outbox_for(su, world.patients[3][2]) == []  # nothing unapproved was sent
    assert (
        su.execute(
            "SELECT count(*) FROM staff_alerts WHERE kind = 'outbound_blocked' AND patient_id = %s",
            (world.patients[3][0],),
        ).fetchone()[0]
        >= 1
    )


@pytest.mark.parametrize("role", ["admin", "clinician", "nurse"])
def test_front_desk_only(api, factory, world, role) -> None:  # noqa: ANN001
    w = _join(api, _h(factory), world, 3)
    r = api.post(f"/frontdesk/waitlist/{w}/remove", headers=_h(factory, role),
                 json={"reason": REASON})  # fmt: skip
    assert r.status_code == 403
    assert api.post(f"/frontdesk/waitlist/{w}/remove", json={"reason": REASON}).status_code == 401
