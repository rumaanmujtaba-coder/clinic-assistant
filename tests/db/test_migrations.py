"""Alembic migrations: up, down, up again on an empty database."""

from __future__ import annotations

import psycopg
from alembic import command
from alembic.config import Config

from services.api.settings import REPO, Settings

EXPECTED_TABLES = {
    "roles",
    "patients",
    "users",
    "auth_sessions",
    "providers",
    "schedules",
    "slots",
    "appointments",
    "waitlist",
    "waitlist_offers",
    "waitlist_removals",
    "visit_summaries",
    "visit_summary_texts",
    "staff_alerts",
    "staff_messages",
    "patient_web_sessions",
    "chat_conversations",
    "chat_mode_events",
    "chat_messages",
    "alert_actions",
    "intake_answers",
    "chat_offers",
    "chat_guard_flags",
    "encounters",
    "artifact_types",
    "artifact_transitions",
    "notes",
    "note_versions",
    "documents",
    "extracted_fields",
    "orders",
    "results",
    "triage_results",
    "follow_ups",
    "referrals",
    "templates",
    "template_versions",
    "patient_messages",
    "outbox",
    "sms_mock_outbox",
    "escalations",
    "escalation_resolutions",
    "consents",
    "audit_log",
    "formulary",
    "vitals",
    "medications",
    "guard_models",
    "template_guard_overrides",
    "template_single_owner_overrides",
    "template_approval_withdrawals",
    "template_override_supersessions",
    "user_deactivations",
    "voice_call_events",
    "callback_outcomes",
    "chat_end_events",
    "chat_message_checks",
}


def _cfg(settings: Settings, db: str) -> Config:
    cfg = Config(str(REPO / "services" / "api" / "alembic.ini"))
    cfg.attributes["url"] = settings.sqlalchemy_url("superuser", db)
    return cfg


def _tables(settings: Settings, db: str) -> set[str]:
    with psycopg.connect(**settings.conn_kwargs("superuser", db)) as conn:
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'clinic' AND table_type = 'BASE TABLE'"
        ).fetchall()
    return {r[0] for r in rows}


def _version(settings: Settings, db: str) -> str | None:
    with psycopg.connect(**settings.conn_kwargs("superuser", db)) as conn:
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    return row[0] if row else None


def test_upgrade_downgrade_upgrade(settings: Settings, fresh_db) -> None:
    db = fresh_db("clinic_migtest")
    cfg = _cfg(settings, db)

    command.upgrade(cfg, "head")
    assert _tables(settings, db) == EXPECTED_TABLES
    assert _version(settings, db) == "0026"

    command.downgrade(cfg, "0004")  # 0005 down restores the 0004 template shape
    assert _tables(settings, db) == EXPECTED_TABLES - {
        "guard_models",
        "template_guard_overrides",
        "template_single_owner_overrides",
        "template_approval_withdrawals",
        "template_override_supersessions",
        "user_deactivations",
        "waitlist_offers",
        "staff_alerts",
        "staff_messages",
        "patient_web_sessions",
        "chat_conversations",
        "chat_mode_events",
        "chat_messages",
        "alert_actions",
        "intake_answers",
        "chat_offers",
        "chat_guard_flags",
        "voice_call_events",
        "callback_outcomes",
        "waitlist_removals",
        "visit_summaries",
        "visit_summary_texts",
        "chat_end_events",
        "chat_message_checks",
    }
    command.upgrade(cfg, "head")

    command.downgrade(cfg, "base")
    assert _tables(settings, db) == set()
    assert _version(settings, db) is None
    with psycopg.connect(**settings.conn_kwargs("superuser", db)) as conn:
        assert (
            conn.execute("SELECT 1 FROM pg_namespace WHERE nspname = 'clinic'").fetchone() is None
        )

    command.upgrade(cfg, "head")
    assert _tables(settings, db) == EXPECTED_TABLES


def test_every_patient_row_is_synthetic(su: psycopg.Connection) -> None:
    import pytest

    with pytest.raises(psycopg.errors.CheckViolation):
        su.execute(
            "INSERT INTO patients (mrn, given_name, family_name, date_of_birth) "
            "VALUES ('MRN-1', 'A', 'B', '1990-01-01')"
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        su.execute(
            "INSERT INTO patients (mrn, synthetic, given_name, family_name, date_of_birth) "
            "VALUES ('SYN-X1', false, 'A', 'B', '1990-01-01')"
        )
    assert su.execute("SELECT bool_and(synthetic) IS NOT FALSE FROM patients").fetchone()[0]


def test_sms_templates_cannot_carry_phi(su: psycopg.Connection) -> None:
    import pytest

    from tests.conftest import template_version_values

    tpl = su.execute(
        "INSERT INTO templates (key, purpose) VALUES ('test.sms_phi', 'test') RETURNING id"
    ).fetchone()[0]
    v = template_version_values(channels=("chat", "sms"), phi_level="phi")
    with pytest.raises(psycopg.errors.CheckViolation, match="templates_sms_no_phi"):
        su.execute(
            "INSERT INTO template_versions (template_id, version, body, slot_schema, forms, "
            "channels, phi_level, origin) VALUES (%s, 1, %s, %s, %s, %s, %s, 'system')",
            (tpl, *v.values()),
        )
