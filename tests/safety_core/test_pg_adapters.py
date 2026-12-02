"""Postgres adapters (services/safety/pg.py) against the test database, end to end with the
seeded catalog: escalation rows, audit chain, patient directory, DB-lookup slots, gate."""

from __future__ import annotations

import datetime as dt

import pytest
from psycopg import errors as E

from services.safety.config import load_config
from services.safety.escalation import EscalationService, TurnContext
from services.safety.gate import OutboundGate, OutboundMessage, OutboundSender, SessionContext
from services.safety.pg import (
    PgAuditSink,
    PgEscalationStore,
    PgPatientDirectory,
    PgSystemData,
    PgTemplateStore,
    seed_catalog,
)
from services.safety.ports import InMemoryAlertSink, InMemoryTransport
from services.safety.provenance import PatientText, appointment_slots
from services.safety.templates.registry import load_catalog


@pytest.fixture
def pg_kit(su, app_conn, factory):
    seed_catalog(su, factory.user("clinician").id, load_catalog(), deploy_profile="dev")
    cfg = load_config()
    audit, alerts = PgAuditSink(app_conn), InMemoryAlertSink()
    transports = {c: InMemoryTransport(c) for c in ("chat", "web", "sms", "voice")}
    sender = OutboundSender(OutboundGate(PgTemplateStore(app_conn), cfg, audit, alerts), transports)
    esc = EscalationService(PgEscalationStore(app_conn), alerts, sender, cfg, audit)
    return esc, sender, transports, alerts


@pytest.mark.parametrize(
    ("text", "severity"),
    [
        ("I can't breathe", "emergency"),
        ("lump in my breast", "urgent"),
        ("stiff neck, fever nahi", "review"),
    ],
)
def test_escalations_are_written_with_their_severity(pg_kit, su, factory, text, severity) -> None:
    esc, _, transports, _ = pg_kit
    patient = factory.patient()
    ctx = TurnContext(
        SessionContext("conv:test-1"), "chat", "en", "conv:test-1", patient_id=patient
    )
    out = esc.process_turn(PatientText(text), ctx)
    row = su.execute(
        "SELECT severity, source, raised_by_service, is_open FROM escalation_status WHERE id = %s",
        (out.escalation_id,),
    ).fetchone()
    assert row[0] == severity and row[1] == "rules" and row[3] is True
    assert row[2].startswith("safety.redflag.lexicon_v")
    audit = su.execute(
        "SELECT details->>'route' FROM audit_log WHERE action = 'escalation.raised' "
        "AND entity_id = %s",
        (out.escalation_id,),
    ).fetchone()
    assert audit is not None
    if severity != "review":
        assert all(d.allowed for d in out.patient_messages)  # seeded templates via the DB store


def test_service_roles_cannot_lower_or_close_an_escalation(pg_kit, app_conn, worker_conn) -> None:
    esc, *_ = pg_kit
    out = esc.process_turn(
        PatientText("I can't breathe"),
        TurnContext(SessionContext("conv:x"), "chat", "en", "conv:x"),
    )
    for conn in (app_conn, worker_conn):
        with pytest.raises(E.InsufficientPrivilege):
            conn.execute(
                "UPDATE escalations SET severity = 'review' WHERE id = %s", (out.escalation_id,)
            )
        with pytest.raises(E.InsufficientPrivilege):
            conn.execute(
                "INSERT INTO escalation_resolutions (escalation_id, resolved_by, reason) "
                "SELECT %s, id, 'auto' FROM users LIMIT 1",
                (out.escalation_id,),
            )


def test_unusual_session_refs_are_hashed_into_the_conversation_ref(pg_kit, su) -> None:
    esc, *_ = pg_kit
    out = esc.process_turn(
        PatientText("I can't breathe"),
        TurnContext(SessionContext("ref with spaces/and slashes"), "chat", "en", "x"),
    )
    ref = su.execute(
        "SELECT conversation_ref FROM escalations WHERE id = %s", (out.escalation_id,)
    ).fetchone()[0]
    assert ref.startswith("sha256:")


def test_gate_decisions_land_in_the_audit_chain(pg_kit, su) -> None:
    _, sender, transports, _ = pg_kit
    from services.safety.provenance import config_slot

    msg = OutboundMessage(
        "chat",
        "ur",
        "identity.locked",
        {"clinic_phone": config_slot(load_config(), "clinic_phone")},
        SessionContext("conv:y"),
        "conv:y",
    )
    d = sender.send(msg)
    assert d.allowed
    row = su.execute(
        "SELECT details FROM audit_log WHERE entity_id = %s", (msg.message_id,)
    ).fetchone()
    assert row[0]["result"] == "pass" and row[0]["content_sha256"] == d.content_sha256


def test_patient_directory_and_db_lookup_slots(su, app_conn, factory) -> None:
    patient = factory.patient()
    mrn, dob = su.execute(
        "SELECT mrn, date_of_birth FROM patients WHERE id = %s", (patient,)
    ).fetchone()
    found = PgPatientDirectory(app_conn).by_mrn(mrn)
    assert found.patient_id == patient and found.date_of_birth == dob
    provider = su.execute(
        "INSERT INTO providers (display_name, specialty) VALUES "
        "('Dr Hina Qureshi', 'gp') RETURNING id"
    ).fetchone()[0]
    starts = dt.datetime(2026, 12, 10, 4, 0, tzinfo=dt.UTC)
    slot = su.execute(
        "INSERT INTO slots (provider_id, starts_at, ends_at, status) VALUES "
        "(%s, %s, %s, 'booked') RETURNING id",
        (provider, starts, starts + dt.timedelta(minutes=15)),
    ).fetchone()[0]
    appt = su.execute(
        "INSERT INTO appointments (patient_id, slot_id, provider_id, booked_via) "
        "VALUES (%s, %s, %s, 'web') RETURNING id",
        (patient, slot, provider),
    ).fetchone()[0]
    slots = appointment_slots(PgSystemData(app_conn), appt, patient)
    assert slots["provider"].value == "Dr Hina Qureshi"
    assert slots["appt_date"].value == dt.date(2026, 12, 10)
    assert slots["appt_time"].value == dt.time(9, 0)
