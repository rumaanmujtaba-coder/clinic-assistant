"""Scheduling engine and waitlist backfill (ADR 0021, ADR 0007 (b)): unit + concurrency tests."""

from __future__ import annotations

import datetime as dt
import threading

import psycopg
import pytest

from services.frontdesk.scheduling import (
    OFFER_TTL,
    Actor,
    Scheduler,
    SchedulingError,
    Waitlist,
)
from tests.frontdesk.fixtures import outbox_for

STAFF = Actor("system", "tests.frontdesk")


def _conn(settings, db) -> psycopg.Connection:
    return psycopg.connect(
        **settings.conn_kwargs("app", db), autocommit=True, options="-c search_path=clinic"
    )


def _audit_actions(su, patient_id) -> list[str]:
    return [
        r[0]
        for r in su.execute(
            "SELECT action FROM audit_log WHERE patient_id = %s ORDER BY seq", (patient_id,)
        ).fetchall()
    ]


def test_book_confirms_by_sms_through_the_gate_and_audits(app_conn, su, world) -> None:
    pid, _mrn, phone, _dob = world.patients[0]
    appt, conf = Scheduler(app_conn).book(pid, world.slots[0], via="front_desk", actor=STAFF)
    assert conf.sms_sent and not conf.sent  # no web session: no web confirmation
    (key, text), *_ = outbox_for(su, phone)
    assert key == "booking.confirmed_sms" and text.startswith("Clinic: your visit is booked")
    assert "Dr" not in text and "Patient" not in text  # SMS: date, time and clinic only
    assert su.execute("SELECT status FROM slots WHERE id = %s", (world.slots[0],)).fetchone() == (
        "booked",
    )
    actions = _audit_actions(su, pid)
    assert "appointment.booked" in actions and "patient_message.gate" in actions
    # The mock-SMS row came through an approved, gated patient message (DB effect check).
    row = su.execute(
        "SELECT pm.state, pm.gate_result, pm.kind FROM sms_mock_outbox o "
        "JOIN patient_messages pm ON pm.id = o.patient_message_id WHERE o.to_number = %s",
        (phone,),
    ).fetchone()
    assert row == ("sent", "pass", "template")
    with pytest.raises(SchedulingError) as e:
        Scheduler(app_conn).book(world.patients[1][0], world.slots[0], via="web", actor=STAFF)
    assert e.value.code == "slot_taken"
    assert appt


def test_concurrent_bookings_of_one_slot_exactly_one_wins(settings, test_db, su, world) -> None:
    """Double-booking prevention under real concurrency: 8 connections race for one slot."""
    slot = world.slots[1]
    barrier = threading.Barrier(8)
    results: list[str] = []
    lock = threading.Lock()

    def worker(i: int) -> None:
        with _conn(settings, test_db) as c:
            sched = Scheduler(c)
            barrier.wait()
            try:
                sched.book(world.patients[i % 4][0], slot, via="web", actor=STAFF)
                r = "ok"
            except SchedulingError as exc:
                r = exc.code
        with lock:
            results.append(r)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["ok"] + ["slot_taken"] * 7
    assert su.execute(
        "SELECT count(*) FROM appointments WHERE slot_id = %s AND status = 'booked'", (slot,)
    ).fetchone() == (1,)


def test_unique_index_refuses_a_second_live_appointment_even_without_the_lock(tx_su, world) -> None:
    """Second line of defence: a writer that skips the slot lock still cannot double-book."""
    pid0, pid1 = world.patients[0][0], world.patients[1][0]
    sql = (
        "INSERT INTO appointments (patient_id, slot_id, provider_id, booked_via) "
        "VALUES (%s, %s, %s, 'web')"
    )
    tx_su.execute(sql, (pid0, world.slots[2], world.provider_id))
    with pytest.raises(psycopg.errors.UniqueViolation):
        tx_su.execute(sql, (pid1, world.slots[2], world.provider_id))


def test_cancel_frees_the_slot_and_reschedule_moves_atomically(app_conn, su, world) -> None:
    pid, _m, phone, _d = world.patients[0]
    s = Scheduler(app_conn)
    appt, _ = s.book(pid, world.slots[0], via="web", actor=STAFF)
    new, _ = s.reschedule(appt, world.slots[1], actor=STAFF, via="web")
    st = dict(su.execute("SELECT id, status FROM slots WHERE id = ANY(%s)", (world.slots[:2],)))
    assert st == {world.slots[0]: "open", world.slots[1]: "booked"}
    assert su.execute("SELECT status FROM appointments WHERE id = %s", (appt,)).fetchone() == (
        "cancelled",
    )
    # A reschedule onto a taken slot changes nothing.
    other, _ = s.book(world.patients[1][0], world.slots[2], via="web", actor=STAFF)
    with pytest.raises(SchedulingError):
        s.reschedule(new, world.slots[2], actor=STAFF, via="web")
    assert su.execute("SELECT status FROM appointments WHERE id = %s", (new,)).fetchone() == (
        "booked",
    )
    s.cancel(new, actor=STAFF)
    keys = [k for k, _t in outbox_for(su, phone)]
    assert keys == ["booking.confirmed_sms", "booking.rescheduled_sms", "booking.cancelled_sms"]
    assert "appointment.rescheduled" in _audit_actions(su, pid)
    assert other


def test_a_patient_cannot_touch_another_patients_appointment(app_conn, world) -> None:
    s = Scheduler(app_conn)
    appt, _ = s.book(world.patients[0][0], world.slots[0], via="web", actor=STAFF)
    intruder = Actor("patient_session", "x", world.patients[1][0])
    with pytest.raises(SchedulingError) as e:
        s.cancel(appt, actor=intruder)
    assert e.value.code == "not_found"


def test_no_show_only_after_the_start(app_conn, world) -> None:
    s = Scheduler(app_conn)
    appt, _ = s.book(world.patients[0][0], world.slots[0], via="web", actor=STAFF)
    with pytest.raises(SchedulingError) as e:
        s.no_show(appt, actor=STAFF)
    assert e.value.code == "not_started"
    later = Scheduler(app_conn, clock=lambda: dt.datetime.now(dt.UTC) + dt.timedelta(days=4))
    later.no_show(appt, actor=STAFF)


# -- waitlist backfill -------------------------------------------------------------------------
def _join(app_conn, world, i, **kw) -> None:
    day = dt.date.today() + dt.timedelta(days=3)
    Waitlist(app_conn).join(
        world.patients[i][0],
        earliest=day,
        latest=day,
        actor=STAFF,
        specialty=world.specialty,
        **kw,
    )


def test_cancellation_offers_the_slot_in_priority_order_and_sms_keyword_accepts(
    app_conn, su, world, factory
) -> None:
    s = Scheduler(app_conn)
    appt, _ = s.book(world.patients[0][0], world.slots[0], via="web", actor=STAFF)
    _join(app_conn, world, 1)  # oldest, routine
    _join(app_conn, world, 2)  # newer, but an approved 'urgent' triage result
    clin, author = factory.user("clinician"), factory.user("nurse")
    tid = su.execute(
        "INSERT INTO triage_results (patient_id, urgency, rationale, origin, created_by) "
        "VALUES (%s, 'urgent', 'synthetic', 'staff', %s) RETURNING id",
        (world.patients[2][0], author.id),
    ).fetchone()[0]
    app_conn.execute(
        "SELECT clinic_transition('triage_result', %s, 'approved', %s)", (tid, clin.token)
    )
    # a DRAFT triage result never changes priority (rule 3)
    su.execute(
        "INSERT INTO triage_results (patient_id, urgency, rationale, origin, created_by) "
        "VALUES (%s, 'emergency', 'synthetic draft', 'staff', %s)",
        (world.patients[1][0], author.id),
    )
    s.cancel(appt, actor=STAFF)
    offers = su.execute(
        "SELECT patient_id, status FROM waitlist_offers WHERE slot_id = %s", (world.slots[0],)
    ).fetchall()
    assert offers == [(world.patients[2][0], "offered")]
    assert su.execute("SELECT status FROM slots WHERE id = %s", (world.slots[0],)).fetchone() == (
        "held",
    )
    phone2 = world.patients[2][2]
    key, text = outbox_for(su, phone2)[-1]
    assert key == "waitlist.offer_sms" and "Reply 1 within 15 minutes" in text
    # the held slot cannot be grabbed by a normal booking
    with pytest.raises(SchedulingError):
        s.book(world.patients[3][0], world.slots[0], via="web", actor=STAFF)
    # free text never accepts; it goes to the front desk
    wl = Waitlist(app_conn)
    assert wl.structured_reply(channel="sms", from_ref=phone2, key="yes please") == "to_front_desk"
    assert su.execute(
        "SELECT kind, severity FROM staff_alerts WHERE patient_id = %s AND kind = 'waitlist_reply'",
        (world.patients[2][0],),
    ).fetchall() == [("waitlist_reply", "review")]
    # the keyword in Urdu digits accepts (۱ = 1)
    assert wl.structured_reply(channel="sms", from_ref=phone2, key=" ۱ ") == "accepted"
    assert su.execute(
        "SELECT patient_id, booked_via FROM appointments WHERE slot_id = %s AND status = 'booked'",
        (world.slots[0],),
    ).fetchone() == (world.patients[2][0], "sms")
    assert outbox_for(su, phone2)[-1][0] == "booking.confirmed_sms"
    actions = _audit_actions(su, world.patients[2][0])
    for a in (
        "waitlist.joined",
        "waitlist.offered",
        "waitlist.offer_message",
        "waitlist.reply_to_front_desk",
        "waitlist.offer_accepted",
        "appointment.booked",
    ):
        assert a in actions, a


def test_open_escalation_is_never_deprioritised(app_conn, su, world) -> None:
    s = Scheduler(app_conn)
    appt, _ = s.book(world.patients[0][0], world.slots[0], via="web", actor=STAFF)
    _join(app_conn, world, 1)
    _join(app_conn, world, 3)
    su.execute(
        "INSERT INTO escalations (patient_id, channel, source, severity, reason_codes, "
        "raised_by_service) VALUES (%s, 'chat', 'rules', 'review', '{test}', 'tests')",
        (world.patients[3][0],),
    )
    s.cancel(appt, actor=STAFF)
    assert su.execute(
        "SELECT patient_id FROM waitlist_offers WHERE slot_id = %s", (world.slots[0],)
    ).fetchone() == (world.patients[3][0],)


def test_decline_and_expiry_move_to_the_next_patient(app_conn, su, world) -> None:
    s = Scheduler(app_conn)
    appt, _ = s.book(world.patients[0][0], world.slots[0], via="web", actor=STAFF)
    for i in (1, 2, 3):
        _join(app_conn, world, i)
    s.cancel(appt, actor=STAFF)

    def live() -> tuple:
        return su.execute(
            "SELECT id, patient_id FROM waitlist_offers WHERE slot_id = %s AND status = 'offered'",
            (world.slots[0],),
        ).fetchone()

    first = live()
    assert first[1] == world.patients[1][0]
    Waitlist(app_conn).decline(first[0], channel="web", actor=STAFF)
    second = live()
    assert second[1] == world.patients[2][0]
    later = lambda: dt.datetime.now(dt.UTC) + OFFER_TTL + dt.timedelta(minutes=1)  # noqa: E731
    assert Waitlist(app_conn, clock=later).expire_due() >= 1
    third = live()
    assert third[1] == world.patients[3][0]
    # an expired offer cannot be accepted
    with pytest.raises(SchedulingError) as e:
        Waitlist(app_conn).accept(second[0], channel="web", actor=STAFF)
    assert e.value.code == "offer_not_live"
    statuses = dict(
        su.execute(
            "SELECT patient_id, status FROM waitlist_offers WHERE slot_id = %s", (world.slots[0],)
        ).fetchall()
    )
    assert statuses == {
        world.patients[1][0]: "declined",
        world.patients[2][0]: "expired",
        world.patients[3][0]: "offered",
    }


def test_concurrent_accepts_first_valid_accept_wins(settings, test_db, app_conn, su, world) -> None:
    s = Scheduler(app_conn)
    appt, _ = s.book(world.patients[0][0], world.slots[0], via="web", actor=STAFF)
    _join(app_conn, world, 1)
    s.cancel(appt, actor=STAFF)
    offer = su.execute(
        "SELECT id FROM waitlist_offers WHERE slot_id = %s AND status = 'offered'",
        (world.slots[0],),
    ).fetchone()[0]
    barrier = threading.Barrier(4)
    out: list[str] = []

    def worker(ch: str) -> None:
        with _conn(settings, test_db) as c:
            wl = Waitlist(c)
            barrier.wait()
            try:
                wl.accept(offer, channel=ch, actor=STAFF)
                out.append("ok")
            except SchedulingError as exc:
                out.append(exc.code)

    ts = [threading.Thread(target=worker, args=(c,)) for c in ("web", "sms", "voice", "web")]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(out) == ["offer_not_live"] * 3 + ["ok"]
    assert su.execute(
        "SELECT count(*) FROM appointments WHERE slot_id = %s AND status = 'booked'",
        (world.slots[0],),
    ).fetchone() == (1,)


def test_dtmf_one_accepts_and_a_red_flag_reply_escalates(app_conn, su, world) -> None:
    s = Scheduler(app_conn)
    appt, _ = s.book(world.patients[0][0], world.slots[0], via="web", actor=STAFF)
    _join(app_conn, world, 1)
    s.cancel(appt, actor=STAFF)
    phone = world.patients[1][2]
    wl = Waitlist(app_conn)
    assert (
        wl.structured_reply(
            channel="sms", from_ref=phone, key="I have crushing chest pain and sweating"
        )
        == "to_front_desk"
    )
    sev = su.execute(
        "SELECT severity FROM escalations WHERE patient_id = %s AND channel = 'sms'",
        (world.patients[1][0],),
    ).fetchone()
    assert sev == ("emergency",)
    alert = su.execute(
        "SELECT severity, escalation_id IS NOT NULL FROM staff_alerts "
        "WHERE patient_id = %s AND kind = 'waitlist_reply'",
        (world.patients[1][0],),
    ).fetchone()
    assert alert == ("emergency", True)
    assert wl.structured_reply(channel="voice", from_ref=phone, key="1") == "accepted"
    # no live offer: nothing is booked, the front desk sees it
    assert wl.structured_reply(channel="sms", from_ref=phone, key="1") == "no_live_offer"


def test_patient_leaves_the_waitlist_and_a_live_offer_moves_on(app_conn, su, world) -> None:
    """Phase 6 part 2b: leaving withdraws the patient's live offer, frees the slot for the next
    patient, ends the entry as cancelled, refuses another patient's entry, and is audited."""
    s = Scheduler(app_conn)
    appt, _ = s.book(world.patients[0][0], world.slots[0], via="web", actor=STAFF)
    _join(app_conn, world, 1)
    _join(app_conn, world, 2)
    s.cancel(appt, actor=STAFF)
    first = su.execute(
        "SELECT waitlist_id, patient_id FROM waitlist_offers WHERE slot_id = %s "
        "AND status = 'offered'",
        (world.slots[0],),
    ).fetchone()
    wl = Waitlist(app_conn)
    other = Actor("patient_session", "x", world.patients[3][0])
    with pytest.raises(SchedulingError):
        wl.leave(first[0], channel="web", actor=other)
    wl.leave(first[0], channel="web", actor=Actor("patient_session", "y", first[1]))
    assert su.execute("SELECT status FROM waitlist WHERE id = %s", (first[0],)).fetchone() == (
        "cancelled",
    )
    offers = su.execute(
        "SELECT patient_id, status FROM waitlist_offers WHERE slot_id = %s ORDER BY offered_at",
        (world.slots[0],),
    ).fetchall()
    assert offers[0] == (first[1], "withdrawn") and offers[1][1] == "offered"
    assert offers[1][0] != first[1]
    with pytest.raises(SchedulingError):  # already left
        wl.leave(first[0], channel="web", actor=Actor("patient_session", "y", first[1]))
    assert su.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'waitlist.left' AND entity_id = %s",
        (str(first[0]),),
    ).fetchone() == (1,)
