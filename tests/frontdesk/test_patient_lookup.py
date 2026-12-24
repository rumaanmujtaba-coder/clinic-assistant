"""Front-desk patient lookup (owner item 9, 2026-12-22, ADR 0030 §8) on Postgres: search by MRN,
phone or name; the view shows name, MRN, phone, preferred language, upcoming appointments and
open waitlist entries and NO clinical data; front-desk role only; every search and view audited
without the search text. Synthetic data only."""

from __future__ import annotations

import datetime as dt

import pytest


def _h(factory, role: str = "front_desk") -> dict:  # noqa: ANN001
    return {"Authorization": f"Bearer {factory.user(role).token}"}


def test_search_by_mrn_phone_and_name(api, factory, world, su) -> None:  # noqa: ANN001
    hs = _h(factory)
    pid, mrn, phone, _dob = world.patients[2]
    # a name no other test's world shares (every world has a "Syn Patient2"; the search returns
    # at most 20, so a shared name depends on how many tests ran before)
    family = f"Patient2x{str(pid)[:8]}"
    su.execute("UPDATE patients SET family_name = %s WHERE id = %s", (family, pid))
    by_mrn = api.get("/frontdesk/lookup", headers=hs, params={"q": mrn}).json()
    assert [r["id"] for r in by_mrn] == [str(pid)]
    # the national form 0xxx… finds the registered +92… number (last 9 digits)
    national = "0" + phone[3:]
    by_phone = api.get("/frontdesk/lookup", headers=hs, params={"q": national}).json()
    assert str(pid) in [r["id"] for r in by_phone]
    by_name = api.get("/frontdesk/lookup", headers=hs, params={"q": f"syn {family}"}).json()
    assert str(pid) in [r["id"] for r in by_name]
    assert set(by_mrn[0]) == {"id", "name", "mrn", "phone", "preferred_language"}


def test_view_contact_appointments_waitlist_and_no_clinical_data(api, factory, world, su) -> None:  # noqa: ANN001
    hs = _h(factory)
    pid = world.patients[0][0]
    api.post("/frontdesk/appointments", headers=hs,
             json={"patient_id": str(pid), "slot_id": str(world.slots[0])})  # fmt: skip
    today = dt.date.today()
    su.execute(
        "INSERT INTO waitlist (patient_id, specialty, earliest, latest) VALUES (%s, %s, %s, %s)",
        (pid, world.specialty, today, today + dt.timedelta(days=9)),
    )
    factory.encounter(pid)  # clinical data exists for this patient...
    v = api.get(f"/frontdesk/lookup/{pid}", headers=hs).json()
    # ADR 0037 (owner 2026-12-23) amends ADR 0030 §8: the latest NURSE-CONFIRMED triage level
    # (level + time only) is shown; none here (no triage for this patient).
    assert set(v) == {"id", "name", "mrn", "phone", "preferred_language", "appointments",
                      "waitlist", "triage"}  # fmt: skip
    assert v["triage"] is None
    assert len(v["appointments"]) == 1
    assert set(v["appointments"][0]) == {"id", "starts_at", "provider_name", "status"}
    assert v["waitlist"][0]["specialty"] == world.specialty
    # ...and none of it is returned (no encounter, note, result, reason code or diagnosis keys)
    flat = str(v).lower()
    for word in ("encounter", "note", "diagnos", "result", "reason", "medication", "allerg"):
        assert word not in flat


def test_every_search_and_view_is_audited_without_the_search_text(
    api,
    factory,
    world,  # noqa: ANN001
    su,
) -> None:  # noqa: ANN001
    hs = _h(factory)
    pid, mrn, _phone, _dob = world.patients[1]
    api.get("/frontdesk/lookup", headers=hs, params={"q": mrn})
    api.get(f"/frontdesk/lookup/{pid}", headers=hs)
    rows = su.execute(
        "SELECT action, details::text FROM audit_log WHERE action IN "
        "('frontdesk.patient_lookup', 'frontdesk.patient_viewed') ORDER BY seq DESC LIMIT 2"
    ).fetchall()
    assert [r[0] for r in rows] == ["frontdesk.patient_viewed", "frontdesk.patient_lookup"]
    assert '"kind": "mrn"' in rows[1][1] and mrn not in rows[1][1]
    assert str(pid) in rows[1][1]


@pytest.mark.parametrize("role", ["admin", "clinician", "nurse"])
def test_front_desk_only(api, factory, world, role) -> None:  # noqa: ANN001
    hs = _h(factory, role)
    assert api.get("/frontdesk/lookup", headers=hs, params={"q": "syn"}).status_code == 403
    assert api.get(f"/frontdesk/lookup/{world.patients[0][0]}", headers=hs).status_code == 403
    assert api.get("/frontdesk/lookup", params={"q": "syn"}).status_code == 401


def test_unknown_patient_404(api, factory) -> None:  # noqa: ANN001
    r = api.get("/frontdesk/lookup/00000000-0000-0000-0000-000000000000", headers=_h(factory))
    assert r.status_code == 404
