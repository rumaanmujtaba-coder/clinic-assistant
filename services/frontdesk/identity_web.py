"""Identity verification for the patient web pages, reusing `services.safety.identity`.

The existing `IdentityVerifier` does the work (MRN or registered phone + date of birth, a one-time
code to the REGISTERED phone through the outbound gate into the mock SMS outbox, same answer
whether or not the details matched, 3 failures lock session + identifier for 15 minutes, every
attempt audited without identifiers). This module only:

- keeps ONE verifier per backend process (its lockout state lives there; ADR 0021 residual:
  a backend restart clears pending codes and lockouts; Phase 16 moves the state to Valkey);
- plugs in the request's Postgres adapters (directory, gate, audit, front-desk queue);
- on `verified`, creates a `patient_web_sessions` row bound to that one patient id and returns
  an opaque token (only its sha256 is stored).
"""

from __future__ import annotations

import datetime as dt
import secrets
import threading
import uuid
from dataclasses import dataclass

import psycopg
from psycopg.types.json import Jsonb

from services.api.security import token_sha256
from services.frontdesk.outbound import PgOutbound
from services.safety.gate import SessionContext
from services.safety.identity import IdentityVerifier
from services.safety.pg import PgPatientDirectory
from services.safety.provenance import PatientText

SESSION_TTL = dt.timedelta(minutes=30)
_LOCK = threading.Lock()
_VERIFIER: IdentityVerifier | None = None


@dataclass(frozen=True)
class VerifyResult:
    status: str
    session_token: str | None = None
    expires_at: dt.datetime | None = None


def _verifier(conn: psycopg.Connection, out: PgOutbound) -> IdentityVerifier:
    global _VERIFIER
    if _VERIFIER is None:
        _VERIFIER = IdentityVerifier(
            PgPatientDirectory(conn), out.sender, out.audit, out.alerts, out.config
        )
    v = _VERIFIER
    v.directory = PgPatientDirectory(conn)
    v.sender = out.sender
    v.audit = out.audit
    v.alerts = out.alerts
    return v


def reset_for_tests() -> None:
    global _VERIFIER
    with _LOCK:
        _VERIFIER = None


def _ref(verification_id: str) -> SessionContext:
    return SessionContext(f"web-verify:{verification_id}")


def new_verification_id() -> str:
    return secrets.token_urlsafe(24)


def start(
    conn: psycopg.Connection,
    verification_id: str,
    *,
    dob: str,
    mrn: str | None,
    phone: str | None,
    language: str,
) -> str:
    out = PgOutbound(conn)
    with _LOCK:
        step = _verifier(conn, out).start(
            _ref(verification_id),
            dob=PatientText(dob),
            mrn=PatientText(mrn) if mrn else None,
            phone=PatientText(phone) if phone else None,
            channel="web",
            language=language,
        )
    return step.status


def confirm(
    conn: psycopg.Connection, verification_id: str, code: str, *, language: str = "en"
) -> VerifyResult:
    out = PgOutbound(conn)
    with _LOCK:
        step = _verifier(conn, out).confirm(
            _ref(verification_id), PatientText(code), channel="web", language=language
        )
    if step.status != "verified" or step.verified_patient_id is None:
        return VerifyResult(step.status)
    token = secrets.token_urlsafe(32)
    now = dt.datetime.now(dt.UTC)
    expires = now + SESSION_TTL
    with conn.transaction():
        sid = conn.execute(
            "INSERT INTO clinic.patient_web_sessions (patient_id, token_sha256, created_at, "
            "expires_at) VALUES (%s, %s, %s, %s) RETURNING id",
            (step.verified_patient_id, token_sha256(token), now, expires),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
            "patient_id, details) VALUES ('service', 'frontdesk.patient_web', "
            "'patient_session.created', 'patient_web_session', %s, %s, %s)",
            (str(sid), step.verified_patient_id, Jsonb({"method": "otp"})),
        )
    return VerifyResult("verified", token, expires)


def session_patient(conn: psycopg.Connection, token: str | None) -> tuple[uuid.UUID, str] | None:
    """(patient id, session id) of a live verified web session, else None."""
    if not token or len(token) > 200:
        return None
    row = conn.execute(
        "SELECT patient_id, id FROM clinic.patient_web_sessions WHERE token_sha256 = %s "
        "AND revoked_at IS NULL AND expires_at > now()",
        (token_sha256(token),),
    ).fetchone()
    return (row[0], str(row[1])) if row else None


def revoke(conn: psycopg.Connection, token: str) -> None:
    conn.execute(
        "UPDATE clinic.patient_web_sessions SET revoked_at = now() WHERE token_sha256 = %s "
        "AND revoked_at IS NULL",
        (token_sha256(token),),
    )
