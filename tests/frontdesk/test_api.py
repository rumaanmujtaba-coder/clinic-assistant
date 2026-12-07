"""Front-desk HTTP API (docs/design/frontdesk-api.md, ADR 0021)."""

from __future__ import annotations

import datetime as dt

from services.staff_messages.guard import check_staff_text
from tests.frontdesk.fixtures import otp_for, outbox_for


def _verify(api, su, patient, *, by: str = "mrn") -> str:
    _pid, mrn, phone, dob = patient
    ident = {"mrn": mrn} if by == "mrn" else {"phone": phone}
    r = api.post("/patient/verify/start", json={**ident, "dob": dob.isoformat()})
    assert r.status_code == 200 and r.json()["status"] == "challenge_issued", r.text
    vid = r.json()["verification_id"]
    r = api.post(
        "/patient/verify/confirm", json={"verification_id": vid, "code": otp_for(su, phone)}
    )
    assert r.json()["status"] == "verified", r.text
    return r.json()["session_token"]


def test_phi_needs_a_verified_session(api) -> None:
    assert api.get("/patient/appointments").status_code == 401
    assert (
        api.get("/patient/appointments", headers={"X-Patient-Session": "forged"}).status_code == 401
    )
    assert (
        api.post(
            "/patient/appointments", json={"slot_id": "00000000-0000-0000-0000-000000000000"}
        ).status_code
        == 401
    )


def test_verify_book_view_reschedule_cancel(api, su, world) -> None:
    tok = _verify(api, su, world.patients[0], by="phone")
    h = {"X-Patient-Session": tok}
    day = (dt.date.today() + dt.timedelta(days=3)).isoformat()
    slots = api.get("/public/slots", params={"date": day, "specialty": world.specialty}).json()
    assert [s["id"] for s in slots] == [str(s) for s in world.slots]
    r = api.post("/patient/appointments", json={"slot_id": slots[0]["id"]}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    # web confirmation = the gated render of the approved PHI template, for this patient only
    assert body["confirmation"]["sent"] and body["confirmation"]["text"].startswith(
        "Your appointment with Dr Test Provider"
    )
    assert body["confirmation"]["sms_sent"]
    appt = body["appointment"]["id"]
    mine = api.get("/patient/appointments", headers=h).json()
    assert [a["id"] for a in mine] == [appt]
    r = api.post(
        f"/patient/appointments/{appt}/reschedule", json={"slot_id": slots[1]["id"]}, headers=h
    )
    assert r.status_code == 200 and r.json()["appointment"]["slot_id"] == slots[1]["id"]
    new = r.json()["appointment"]["id"]
    # someone else's session cannot see or cancel it
    other = _verify(api, su, world.patients[1])
    assert (
        api.post(
            f"/patient/appointments/{new}/cancel", headers={"X-Patient-Session": other}
        ).status_code
        == 404
    )
    assert api.get("/patient/appointments", headers={"X-Patient-Session": other}).json() == []
    r = api.post(f"/patient/appointments/{new}/cancel", headers=h)
    assert r.status_code == 200 and r.json()["appointment"]["status"] == "cancelled"
    keys = [k for k, _ in outbox_for(su, world.patients[0][2])]
    assert keys == [
        "identity.otp_code",
        "booking.confirmed_sms",
        "booking.rescheduled_sms",
        "booking.cancelled_sms",
    ]


def test_three_wrong_codes_lock_and_alert_the_front_desk(api, su, world) -> None:
    """A wrong code invalidates the code (services.safety.identity); the patient asks for a new
    one on the same verification. Three failures lock it AND the identifier for 15 minutes."""
    _pid, mrn, phone, dob = world.patients[2]
    vid, statuses = None, []
    for _ in range(3):
        r = api.post(
            "/patient/verify/start",
            json={"mrn": mrn, "dob": dob.isoformat(), "verification_id": vid},
        )
        vid = r.json()["verification_id"]
        real = otp_for(su, phone)
        wrong = "000000" if real != "000000" else "111111"
        r = api.post("/patient/verify/confirm", json={"verification_id": vid, "code": wrong})
        statuses.append(r.json()["status"])
    assert statuses == ["failed", "failed", "locked"]
    r = api.post("/patient/verify/confirm", json={"verification_id": vid, "code": real})
    assert r.json()["status"] == "locked"
    # a brand-new verification for the same MRN is locked too (identifier lockout)
    r = api.post("/patient/verify/start", json={"mrn": mrn, "dob": dob.isoformat()})
    assert r.json()["status"] == "locked"
    q = su.execute("SELECT count(*) FROM staff_alerts WHERE kind = 'identity_locked'").fetchone()
    assert q[0] >= 1


def test_wrong_details_get_the_same_answer_and_no_code(api, su, world) -> None:
    _pid, mrn, phone, _dob = world.patients[3]
    r = api.post("/patient/verify/start", json={"mrn": mrn, "dob": "1900-01-01"})
    assert r.json()["status"] == "challenge_issued"
    assert outbox_for(su, phone) == []


def test_front_desk_role_books_on_behalf_and_sees_schedule_outbox_queue(
    api, su, world, factory
) -> None:
    fd = factory.user("front_desk")
    h = {"Authorization": f"Bearer {fd.token}"}
    nurse = factory.user("nurse")
    assert (
        api.get("/frontdesk/queue", headers={"Authorization": f"Bearer {nurse.token}"}).status_code
        == 403
    )
    assert api.get("/frontdesk/queue").status_code == 401
    pid = world.patients[0][0]
    found = api.get("/frontdesk/patients", params={"q": world.patients[0][1]}, headers=h).json()
    assert [p["id"] for p in found] == [str(pid)]
    r = api.post(
        "/frontdesk/appointments",
        json={"patient_id": str(pid), "slot_id": str(world.slots[0])},
        headers=h,
    )
    assert r.status_code == 200 and r.json()["appointment"]["booked_via"] == "front_desk"
    assert r.json()["confirmation"]["sms_sent"] and r.json()["confirmation"]["text"] is None
    day = (dt.date.today() + dt.timedelta(days=3)).isoformat()
    sched = api.get("/frontdesk/schedule", params={"date": day}, headers=h).json()
    mine = next(p for p in sched if p["provider_id"] == str(world.provider_id))
    assert mine["slots"][0]["appointment"]["patient_id"] == str(pid)
    assert (
        api.post(
            "/frontdesk/appointments",
            json={"patient_id": str(world.patients[1][0]), "slot_id": str(world.slots[0])},
            headers=h,
        ).status_code
        == 409
    )
    ob = api.get("/frontdesk/outbox", headers=h).json()
    assert ob[0]["template_key"] == "booking.confirmed_sms"
    # cancel -> waitlist offer -> SMS reply '1' accepted through the console simulator
    api.post(
        "/frontdesk/waitlist",
        json={
            "patient_id": str(world.patients[1][0]),
            "specialty": world.specialty,
            "earliest": day,
            "latest": day,
        },
        headers=h,
    )
    appt = r.json()["appointment"]["id"]
    assert api.post(f"/frontdesk/appointments/{appt}/cancel", headers=h).status_code == 200
    wl = api.get("/frontdesk/waitlist", headers=h).json()
    entry = next(e for e in wl if e["patient_id"] == str(world.patients[1][0]))
    assert entry["status"] == "offered" and entry["offer"]["slot_id"] == str(world.slots[0])
    r = api.post(
        "/frontdesk/sms/inbound", json={"from_number": world.patients[1][2], "body": "1"}, headers=h
    )
    assert r.json() == {"outcome": "accepted"}
    queue = api.get("/frontdesk/queue", headers=h).json()
    order = {"emergency": 0, "urgent": 1, "review": 2, "info": 3}
    esc = [i for i in queue if i["kind"] == "escalation"]
    assert queue[: len(esc)] == esc  # escalations pinned at the top
    rest = [order[i["urgency"]] for i in queue[len(esc) :]]
    assert rest == sorted(rest)


def test_staff_message_is_human_authored_recorded_audited_and_blocked_without_runtime_guard(
    api, su, world, factory
) -> None:
    fd = factory.user("front_desk")
    h = {"Authorization": f"Bearer {fd.token}"}
    pid = world.patients[0][0]
    r = api.post(
        "/frontdesk/messages",
        json={"patient_id": str(pid), "body": "We will call you at 3."},
        headers=h,
    )
    assert r.json()["status"] == "blocked"
    assert r.json()["reason_code"] == "guard.unavailable_non_template_text"
    assert r.json()["human_authored"] is True
    listed = api.get("/frontdesk/messages", params={"patient_id": str(pid)}, headers=h).json()
    assert listed[0]["body"] == "We will call you at 3." and listed[0]["human_authored"]
    assert su.execute(
        "SELECT details->>'human_authored' FROM audit_log WHERE action = 'staff_message.gate' "
        "AND entity_id = %s",
        (r.json()["id"],),
    ).fetchone() == ("true",)
    # nothing reached a patient channel
    assert su.execute(
        "SELECT count(*) FROM patient_messages WHERE patient_id = %s AND kind = 'staff_reply'",
        (pid,),
    ).fetchone() == (0,)


def test_staff_message_gate_rules() -> None:
    class Guard:
        def __init__(self, v: str) -> None:
            self.v = v

        def check(self, text: str) -> str:
            return self.v

    def short(text: str, guard: object | None) -> tuple[str, str]:
        c = check_staff_text(text, guard)
        return c.result, c.reason_code

    assert short("Please take 500 mg paracetamol twice daily", Guard("safe"))[0] == "block"
    assert short("We will call you today.", None) == (
        "block",
        "guard.unavailable_non_template_text",
    )
    assert short("We will call you today.", Guard("unsafe")) == ("block", "guard.not_safe")
    assert short("We will call you today.", Guard("controversial")) == ("block", "guard.not_safe")
    assert short("We will call you today.", Guard("error")) == ("block", "guard.error")
    assert short("We will call you today.", Guard("safe")) == ("pass", "pass")


class _FakeGuardB:
    """Stands in for services.safety.outbound_guard.OutboundGuardB (no model call)."""

    def __init__(self, label: str = "safe", exc: Exception | None = None) -> None:
        self.label, self.exc, self.seen = label, exc, []

    def verdict(self, text: str):  # noqa: ANN201
        from services.safety.outbound_guard import OutboundVerdict

        self.seen.append(text)
        if self.exc:
            raise self.exc
        return OutboundVerdict(self.label, "ok", "call-test-1")


def test_staff_message_sent_after_checks_reaches_only_the_verified_patient(
    api, su, world, factory
) -> None:
    fd = factory.user("front_desk")
    h = {"Authorization": f"Bearer {fd.token}"}
    pid = world.patients[0][0]
    guard = _FakeGuardB("safe")
    api.app.state.staff_guard_provider = lambda: guard
    text = "Your appointment on Tuesday is confirmed. Please bring your reports."
    r = api.post("/frontdesk/messages", json={"patient_id": str(pid), "body": text}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "sent" and r.json()["block_kind"] is None
    assert guard.seen == [text]
    mid = r.json()["id"]
    # the guard verdict is an AI output: model id, prompt version, source link (rule 4)
    row = su.execute(
        "SELECT model_id, prompt_version, source_links, details->>'label' FROM audit_log "
        "WHERE action = 'staff_message.guard_b' AND entity_id = %s",
        (mid,),
    ).fetchone()
    assert row[0].endswith("/safety-classifier-30b-approval-v1")
    assert row[1] == "safety-classifier-30b-approval-v1"
    assert row[2] == [f"staff_message:{mid}"] and row[3] == "safe"
    # delivery: the verified patient sees it; another patient and no session do not
    assert api.get("/patient/messages").status_code == 401
    mine = api.get(
        "/patient/messages", headers={"X-Patient-Session": _verify(api, su, world.patients[0])}
    )
    assert [m["body"] for m in mine.json()] == [text]
    other = api.get(
        "/patient/messages", headers={"X-Patient-Session": _verify(api, su, world.patients[1])}
    )
    assert other.json() == []
    assert su.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'staff_message.shown' AND patient_id = %s",
        (pid,),
    ).fetchone() == (1,)
    # never over SMS (H11-C3)
    assert su.execute(
        "SELECT count(*) FROM sms_mock_outbox WHERE rendered_text LIKE %s", (f"%{text[:20]}%",)
    ).fetchone() == (0,)


def test_staff_message_clinical_content_is_blocked_with_the_clinical_reason(
    api, su, world, factory
) -> None:
    fd = factory.user("front_desk")
    h = {"Authorization": f"Bearer {fd.token}"}
    pid = world.patients[0][0]
    guard = _FakeGuardB("safe")
    api.app.state.staff_guard_provider = lambda: guard
    r = api.post(
        "/frontdesk/messages",
        json={"patient_id": str(pid), "body": "Take paracetamol 500 mg twice a day."},
        headers=h,
    ).json()
    assert r["status"] == "blocked" and r["block_kind"] == "clinical"
    assert r["reason_code"].startswith("content.")
    assert guard.seen == []  # detectors block first; the model is not asked
    # Widened checks (owner 2026-12-07, ADR 0023 §1): reassurance is now caught without a model.
    r = api.post(
        "/frontdesk/messages",
        json={"patient_id": str(pid), "body": "Your results look fine, no need to come in."},
        headers=h,
    ).json()
    assert r["status"] == "blocked" and r["block_kind"] == "clinical"
    assert r["reason_code"] == "content.result_disclosure"
    assert guard.seen == []
    guard.label = "unsafe"  # clinical content the deterministic checks miss: guard B blocks it
    r = api.post(
        "/frontdesk/messages",
        json={"patient_id": str(pid), "body": "Rest at home today and drink plenty of water."},
        headers=h,
    ).json()
    assert r == {
        **r,
        "status": "blocked",
        "reason_code": "guard.not_safe",
        "block_kind": "clinical",
    }
    listed = api.get("/frontdesk/messages", params={"patient_id": str(pid)}, headers=h).json()
    assert {m["block_kind"] for m in listed} == {"clinical"}
    tok = _verify(api, su, world.patients[0])
    assert api.get("/patient/messages", headers={"X-Patient-Session": tok}).json() == []


def test_staff_message_guard_failure_blocks_as_unavailable(api, su, world, factory) -> None:
    fd = factory.user("front_desk")
    h = {"Authorization": f"Bearer {fd.token}"}
    pid = world.patients[0][0]

    def boom():  # noqa: ANN202
        raise RuntimeError("provider down")

    for provider, code in (
        (None, "guard.unavailable_non_template_text"),
        (boom, "guard.unavailable_non_template_text"),
        (lambda: _FakeGuardB(exc=TimeoutError("t")), "guard.error"),
        (lambda: _FakeGuardB("error"), "guard.error"),
    ):
        api.app.state.staff_guard_provider = provider
        r = api.post(
            "/frontdesk/messages",
            json={"patient_id": str(pid), "body": "We will call you at 3."},
            headers=h,
        ).json()
        assert (r["status"], r["reason_code"], r["block_kind"]) == ("blocked", code, "unavailable")
    tok = _verify(api, su, world.patients[0])
    assert api.get("/patient/messages", headers={"X-Patient-Session": tok}).json() == []


def test_public_status_is_limited_without_an_ai_health_url(api) -> None:
    r = api.get("/public/status").json()
    assert r["assistant"] == "limited" and r["clinic_phone"].startswith("+")
