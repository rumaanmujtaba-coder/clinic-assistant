"""Postgres adapters for the safety core (ADR 0013).

- `PgAuditSink`        -> clinic.audit_log (INSERT only; ids, codes and hashes, never text)
- `PgEscalationStore`  -> clinic.escalations (INSERT only; append-only table)
- `PgTemplateStore`    -> clinic.templates / clinic.template_versions (approved + effective)
- `PgPatientDirectory` -> clinic.patients (identity verification lookups)
- `PgSystemData`       -> registered `SystemDataReader` for DB-lookup slot minting
- `seed_catalog()`     -> loads catalog.yaml through the SEED PROFILE (dev/test only)

Connections are psycopg 3 sync connections as `clinic_app` / `clinic_worker` (autocommit).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import uuid
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from services.safety.identity import PatientIdentity
from services.safety.ports import Alert, AuditEntry, EscalationRecord
from services.safety.provenance import AppointmentRow, register_reader
from services.safety.templates.registry import (
    OVERRIDE_BASIS,
    OVERRIDE_LABEL,
    SEED_LABEL,
    SINGLE_OWNER_BASIS,
    SINGLE_OWNER_LABEL,
    Approval,
    Forms,
    GuardVerdict,
    TemplateError,
    TemplateVersion,
    validate_template,
)

_REF = re.compile(r"^[A-Za-z0-9_:-]{1,80}$")


def _conversation_ref(ref: str) -> str:
    """clinic.escalations.conversation_ref accepts a restricted alphabet; hash anything else."""
    return ref if _REF.match(ref) else "sha256:" + hashlib.sha256(ref.encode()).hexdigest()[:64]


class PgAuditSink:
    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn

    def write(self, entry: AuditEntry) -> None:  # raises on failure (callers fail closed)
        self.conn.execute(
            "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
            "patient_id, details, model_id, prompt_version, source_links) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                entry.actor_type,
                entry.actor_id,
                entry.action,
                entry.entity_type,
                entry.entity_id,
                entry.patient_id,
                Jsonb(entry.details),
                entry.model_id,
                entry.prompt_version,
                Jsonb(list(entry.source_links)) if entry.source_links is not None else None,
            ),
        )


class PgEscalationStore:
    """INSERT only. There is no update, resolve or delete method (CLAUDE.md rule 2)."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn

    def raise_escalation(self, rec: EscalationRecord) -> str:
        service = rec.raised_by_service
        if rec.lexicon_version is not None:
            service = f"{service}.lexicon_v{rec.lexicon_version}"
        row = self.conn.execute(
            "INSERT INTO clinic.escalations (patient_id, conversation_ref, channel, source, "
            "severity, reason_codes, raised_by_service, model_id, prompt_version) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                rec.patient_id,
                _conversation_ref(rec.conversation_ref),
                rec.channel,
                rec.source,
                rec.severity,
                list(rec.reason_codes),
                service,
                rec.model_id,
                rec.prompt_version,
            ),
        ).fetchone()
        return str(row[0])


_TEMPLATE_SQL = """
SELECT t.key, t.purpose, tv.id, tv.version, tv.channels, tv.phi_level, tv.slot_schema, tv.forms,
       tv.content_sha256, tv.created_by, tv.approved_by, tv.approved_at, tv.approval_basis,
       tv.guard_model_id, tv.guard_verdict, tv.guard_checked_at, tv.guard_content_sha256,
       u.role AS approver_role, clinic.template_version_effective(tv.id) AS effective
  FROM clinic.templates t
  JOIN clinic.template_versions tv ON tv.template_id = t.id AND tv.state = 'approved'
  LEFT JOIN clinic.users u ON u.id = tv.approved_by
 WHERE t.key = %s
"""


class PgTemplateStore:
    """Reads the approved version of a key. The database decides whether it takes effect
    (clinic.template_version_effective); the static checks are re-run here (defence in depth)."""

    def __init__(self, conn: psycopg.Connection, *, deploy_profile: str = "dev") -> None:
        self.conn = conn
        self.deploy_profile = deploy_profile

    def current(self, key: str) -> tuple[TemplateVersion, Approval]:
        row = self.conn.execute(_TEMPLATE_SQL, (key,)).fetchone()
        if row is None:
            exists = self.conn.execute(
                "SELECT 1 FROM clinic.templates WHERE key = %s", (key,)
            ).fetchone()
            raise TemplateError("template.not_approved" if exists else "template.unknown")
        (
            k,
            purpose,
            _tv_id,
            version,
            channels,
            phi,
            slots,
            forms,
            sha,
            created_by,
            approved_by,
            approved_at,
            basis,
            guard_model,
            guard_verdict,
            guard_at,
            guard_sha,
            approver_role,
            effective,
        ) = row
        if not effective:
            raise TemplateError("template.not_current")
        basis = basis or "model_guard"
        if basis == "seed_profile_unguarded" and self.deploy_profile == "production":
            raise TemplateError("template.seed_approval_in_production")
        t = TemplateVersion(
            key=k,
            version=version,
            purpose=purpose,
            channels=tuple(channels),
            phi_level=phi,
            slots=dict(slots),
            forms={lang: Forms(f["display"], f["tts"]) for lang, f in forms.items()},
            created_by=str(created_by) if created_by else None,
            db_content_sha256=sha,
        )
        validate_template(t)
        verdict = None
        if basis == "model_guard":
            if guard_verdict != "safe" or guard_sha != sha:
                raise TemplateError("template.no_guard_verdict")
            verdict = GuardVerdict(guard_model, guard_verdict, guard_sha, guard_at)
        elif basis in (OVERRIDE_BASIS, SINGLE_OWNER_BASIS):
            # The database already re-checked the override (effective above); the guard's
            # `unsafe` verdict stays visible on the approval (ADR 0018 §8, §8.6).
            if guard_verdict != "unsafe" or guard_sha != sha:
                raise TemplateError("template.override_inconsistent")
            verdict = GuardVerdict(guard_model, guard_verdict, guard_sha, guard_at)
        elif basis != "seed_profile_unguarded":
            raise TemplateError("template.unknown_approval_basis")
        return t, Approval(
            k,
            version,
            sha,
            basis,
            str(approved_by),
            approver_role or "",
            approved_at,
            verdict,
            SEED_LABEL
            if basis == "seed_profile_unguarded"
            else OVERRIDE_LABEL
            if basis == OVERRIDE_BASIS
            else SINGLE_OWNER_LABEL
            if basis == SINGLE_OWNER_BASIS
            else "",
        )


class PgPatientDirectory:
    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn

    _COLS = "id, mrn, date_of_birth, phone, preferred_language"

    def by_mrn(self, mrn: str) -> PatientIdentity | None:
        row = self.conn.execute(
            f"SELECT {self._COLS} FROM clinic.patients WHERE mrn = %s",  # noqa: S608 - constant
            (mrn,),
        ).fetchone()
        return PatientIdentity(*row) if row else None

    def by_phone(self, phone: str) -> list[PatientIdentity]:
        rows = self.conn.execute(
            f"SELECT {self._COLS} FROM clinic.patients WHERE phone = %s",  # noqa: S608 - constant
            (phone,),
        ).fetchall()
        return [PatientIdentity(*r) for r in rows]


@register_reader
class PgSystemData:
    """The production `SystemDataReader`: values come straight from the database."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn

    def appointment(self, appointment_id: uuid.UUID) -> AppointmentRow | None:
        row = self.conn.execute(
            "SELECT a.id, a.patient_id, p.display_name, s.starts_at, a.status "
            "  FROM clinic.appointments a JOIN clinic.slots s ON s.id = a.slot_id "
            "  JOIN clinic.providers p ON p.id = a.provider_id WHERE a.id = %s",
            (appointment_id,),
        ).fetchone()
        return AppointmentRow(*row) if row else None

    def slot_start(self, slot_id: uuid.UUID) -> dt.datetime | None:
        row = self.conn.execute(
            "SELECT starts_at FROM clinic.slots WHERE id = %s", (slot_id,)
        ).fetchone()
        return row[0] if row else None

    def slot_provider(self, slot_id: uuid.UUID) -> str | None:
        row = self.conn.execute(
            "SELECT p.display_name FROM clinic.slots s JOIN clinic.providers p "
            "ON p.id = s.provider_id WHERE s.id = %s",
            (slot_id,),
        ).fetchone()
        return row[0] if row else None

    def provider_name(self, provider_id: uuid.UUID) -> str | None:
        """An ACTIVE provider's display name (ADR 0040)."""
        row = self.conn.execute(
            "SELECT display_name FROM clinic.providers WHERE id = %s AND active", (provider_id,)
        ).fetchone()
        return row[0] if row else None


class PgAlertSink:
    """Front-desk queue items (clinic.staff_alerts, append-only; migration 0009). Codes and ids
    only; the session reference is stored as a hash."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn

    def alert(self, alert: Alert) -> None:
        self.conn.execute(
            "INSERT INTO clinic.staff_alerts (kind, audience, severity, session_ref_sha256, "
            "patient_id, reason_codes, escalation_id) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                alert.kind,
                alert.audience,
                alert.severity,
                hashlib.sha256(alert.session_ref.encode()).hexdigest(),
                alert.patient_id,
                list(alert.reason_codes),
                alert.escalation_id,
            ),
        )


# -- seed profile ---------------------------------------------------------------------------------
def _forms_json(t: TemplateVersion) -> dict[str, Any]:
    return {lang: {"display": f.display, "tts": f.tts} for lang, f in sorted(t.forms.items())}


def seed_catalog(
    conn: psycopg.Connection,
    approver_id: uuid.UUID,
    templates: dict[str, TemplateVersion],
    *,
    deploy_profile: str,
) -> dict[str, str]:
    """DEV/TEST ONLY: load catalog templates into the database and approve them through the seed
    profile (clinic.seed_approve_template, labelled `seed_profile_unguarded`). Idempotent.

    `conn` must be an operator (superuser) connection: the seed function has no service grant.
    Returns {key: "inserted+approved" | "already approved" | "approved"}."""
    if deploy_profile == "production":
        raise TemplateError("approval.seed_profile_refused_in_production")
    if (
        conn.execute(
            "SELECT to_regprocedure('clinic.seed_approve_template(uuid, uuid)')"
        ).fetchone()[0]
        is None
    ):
        raise TemplateError("approval.seed_profile_not_installed")
    out: dict[str, str] = {}
    for key, t in sorted(templates.items()):
        validate_template(t)
        tid = conn.execute(
            "INSERT INTO clinic.templates (key, purpose) VALUES (%s, %s) "
            "ON CONFLICT (key) DO UPDATE SET purpose = EXCLUDED.purpose RETURNING id",
            (key, t.purpose),
        ).fetchone()[0]
        forms = _forms_json(t)
        existing = conn.execute(
            "SELECT id, state, forms, slot_schema, channels, phi_level "
            "  FROM clinic.template_versions WHERE template_id = %s AND version = %s",
            (tid, t.version),
        ).fetchone()
        status = "approved"
        if existing is None:
            tv = conn.execute(
                "INSERT INTO clinic.template_versions (template_id, version, body, slot_schema, "
                "forms, channels, phi_level, origin) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, 'system') RETURNING id, state",
                (
                    tid,
                    t.version,
                    t.forms["en"].display,
                    Jsonb(t.slots),
                    Jsonb(forms),
                    list(t.channels),
                    t.phi_level,
                ),
            ).fetchone()
            tv_id, state = tv
            status = "inserted+approved"
        else:
            tv_id, state, db_forms, db_slots, db_channels, db_phi = existing
            same = (
                db_forms == json.loads(json.dumps(forms))
                and db_slots == t.slots
                and tuple(db_channels) == t.channels
                and db_phi == t.phi_level
            )
            if not same:
                raise TemplateError("template.version_content_changed", f"{key} v{t.version}")
        if state == "draft":
            conn.execute("SELECT clinic.seed_approve_template(%s, %s)", (tv_id, approver_id))
        elif state == "approved":
            status = "already approved"
        else:
            raise TemplateError("template.seed_state", f"{key} v{t.version} is {state}")
        out[key] = status
    return out


def seeded_at(conn: psycopg.Connection, key: str) -> dt.datetime | None:
    row = conn.execute(
        "SELECT tv.approved_at FROM clinic.template_versions tv JOIN clinic.templates t "
        "ON t.id = tv.template_id WHERE t.key = %s AND tv.state = 'approved'",
        (key,),
    ).fetchone()
    return row[0] if row else None
