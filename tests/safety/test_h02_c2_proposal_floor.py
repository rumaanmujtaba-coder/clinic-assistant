"""H02-C2 (owner bug E-x): the triage proposal the nurse console serves is never below the
CURRENT escalation floor, and confirming it is never refused.

A DRAFT proposal is a snapshot written when the intake closed; the floor is live (an emergency
raised later in the same conversation, or an open escalation of the same patient on another
conversation or call). The console serves the proposal raised to the floor; confirming that
raised level goes through the audited `clinic.confirm_triage` change path with an automatic
reason; the stored draft row is never edited; levels below the floor are never offered and
Postgres still refuses them. Synthetic data; no model is called. NEVER weaken this test to make
it pass (CLAUDE.md rule 7)."""

from __future__ import annotations

import itertools
import secrets

import pytest

from services.intake import flow

pytestmark = pytest.mark.safety


def _ref() -> str:
    return "chat:" + secrets.token_hex(16)


def _draft(su, urgency, *, ref=None, patient=None):  # noqa: ANN001, ANN202
    return su.execute(
        "INSERT INTO triage_results (patient_id, intake_ref, urgency, rationale, origin, "
        "model_id, prompt_version, source_links) VALUES (%s, %s, %s, "
        "'severity.severe.onset_today', 'system', 'rules:intake', 'triage-proposal-v1', "
        "'[\"chat:x:msg:1\"]') RETURNING id",
        (patient, ref, urgency),
    ).fetchone()[0]


def _escalate(su, severity, *, ref=None, patient=None, channel="chat"):  # noqa: ANN001, ANN202
    return su.execute(
        "INSERT INTO escalations (patient_id, conversation_ref, channel, source, severity, "
        "reason_codes, raised_by_service) VALUES (%s, %s, %s, 'rules', %s, "
        "ARRAY['test.h02_c2'], 'test') RETURNING id",
        (patient, ref, channel, severity),
    ).fetchone()[0]


def _served(api, hn, tid) -> dict:  # noqa: ANN001
    return next(x for x in api.get("/triage/drafts", headers=hn).json() if x["id"] == str(tid))


def test_raise_to_floor_never_below_and_never_lowers() -> None:
    for level, floor in itertools.product(flow.LEVELS, flow.LEVELS):
        out, why = flow.raise_to_floor(level, ["x"], floor)
        assert flow.LEVELS.index(out) == max(flow.LEVELS.index(level), flow.LEVELS.index(floor))
        assert why[0] == "x"
        assert (f"raised_to_floor.{floor}" in why) == (out != level)
    assert flow.raise_to_floor("garbage", [], "routine")[0] == "emergency"  # uncertainty


def test_escalation_floor_matches_the_database_rule(su, app_conn, factory) -> None:
    """The helper the engine uses at intake close reads the same rule the trigger applies."""
    ref = _ref()
    assert flow.escalation_floor(app_conn, ref, None) == "routine"
    _escalate(su, "review", ref=ref)
    assert flow.escalation_floor(app_conn, ref, None) == "soon"
    _escalate(su, "emergency", ref=ref)
    assert flow.escalation_floor(app_conn, ref, None) == "emergency"
    pid = factory.patient()  # another conversation/call of the same patient counts too
    _escalate(su, "urgent", ref=_ref(), patient=pid, channel="voice")
    assert flow.escalation_floor(app_conn, _ref(), pid) == "urgent"


def test_served_proposal_raised_when_emergency_follows_the_draft(api, su, factory) -> None:
    """The owner's case: proposed urgent, then an emergency later in the conversation."""
    nurse = factory.user("nurse")
    hn = {"Authorization": f"Bearer {nurse.token}"}
    ref = _ref()
    tid = _draft(su, "urgent", ref=ref)
    _escalate(su, "emergency", ref=ref)  # raised AFTER the draft was written
    d = _served(api, hn, tid)
    assert d["proposed"] == "emergency" and d["floor"] == "emergency"
    assert d["stored_proposed"] == "urgent" and d["raised_to_floor"] is True
    assert "raised_to_floor.emergency" in d["rationale"]
    assert d["allowed_levels"] == ["emergency"]  # nothing below the floor is offered
    # the stored draft row is unchanged (append-only / state machine)
    assert su.execute("SELECT urgency, state FROM triage_results WHERE id = %s",
                      (tid,)).fetchone() == ("urgent", "draft")  # fmt: skip
    # the stored (below-floor) level is still refused by Postgres
    r = api.post(f"/triage/{tid}/confirm", json={"urgency": "urgent"}, headers=hn)
    assert r.status_code == 409 and r.json()["detail"] == "below_escalation_floor"
    # confirming the SERVED proposal succeeds, through the audited change path
    r = api.post(f"/triage/{tid}/confirm", json={"urgency": d["proposed"]}, headers=hn)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["changed"] is True and out["raised_to_floor"] is True
    assert su.execute("SELECT state, rejection_reason FROM triage_results WHERE id = %s",
                      (tid,)).fetchone()[0] == "rejected"  # fmt: skip
    assert su.execute(
        "SELECT state, urgency, origin, replaces, approved_by FROM triage_results WHERE id = %s",
        (out["id"],),
    ).fetchone() == ("approved", "emergency", "staff", tid, nurse.id)
    assert su.execute(
        "SELECT details->>'proposed', details->>'confirmed', details->>'reason_sha256' "
        "FROM audit_log WHERE action = 'triage.changed' AND entity_id = %s",
        (out["id"],),
    ).fetchone()[:2] == ("urgent", "emergency")


def test_patient_floor_from_another_conversation_raises_the_served_proposal(
    api, su, factory
) -> None:
    hn = {"Authorization": f"Bearer {factory.user('nurse').token}"}
    pid = factory.patient()
    tid = _draft(su, "routine", ref=_ref(), patient=pid)
    _escalate(su, "urgent", ref=_ref(), patient=pid, channel="voice")
    d = _served(api, hn, tid)
    assert d["proposed"] == "urgent" and d["allowed_levels"] == ["urgent", "emergency"]
    r = api.post(f"/triage/{tid}/confirm", json={"urgency": "urgent"}, headers=hn)
    assert r.status_code == 200 and r.json()["raised_to_floor"] is True


def test_only_the_floor_level_gets_the_automatic_reason(api, su, factory) -> None:
    """A change to any other level still needs the nurse's own reason; below the floor is
    refused whatever the reason."""
    hn = {"Authorization": f"Bearer {factory.user('nurse').token}"}
    ref = _ref()
    tid = _draft(su, "soon", ref=ref)
    _escalate(su, "urgent", ref=ref)
    r = api.post(f"/triage/{tid}/confirm", json={"urgency": "emergency"}, headers=hn)
    assert r.status_code == 409 and r.json()["detail"] == "reason_required"
    body = {"urgency": "routine", "reason": "looks minor to me"}
    r = api.post(f"/triage/{tid}/confirm", json=body, headers=hn)
    assert r.status_code == 409 and r.json()["detail"] == "below_escalation_floor"
    assert su.execute("SELECT state FROM triage_results WHERE id = %s", (tid,)).fetchone() == (
        "draft",
    )


def test_not_raised_when_floor_is_lower_and_no_auto_reason(api, su, factory) -> None:
    hn = {"Authorization": f"Bearer {factory.user('nurse').token}"}
    ref = _ref()
    tid = _draft(su, "urgent", ref=ref)
    _escalate(su, "review", ref=ref)
    d = _served(api, hn, tid)
    assert d["proposed"] == "urgent" and d["raised_to_floor"] is False
    assert d["allowed_levels"] == ["soon", "urgent", "emergency"]
    r = api.post(f"/triage/{tid}/confirm", json={"urgency": "urgent"}, headers=hn)
    assert r.status_code == 200 and r.json()["changed"] is False
