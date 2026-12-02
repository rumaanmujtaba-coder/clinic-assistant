"""Per-artifact draft builders and effective states, shared by DB and safety tests."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

import psycopg

from tests.conftest import AI_PROVENANCE, Factory, template_version_values

NOW = "clock_timestamp()"


def _insert(conn: psycopg.Connection, table: str, values: dict[str, object]) -> uuid.UUID:
    cols = ", ".join(values)
    marks = ", ".join(["%s"] * len(values))
    return conn.execute(
        f"INSERT INTO {table} ({cols}) VALUES ({marks}) RETURNING id",  # noqa: S608 - test only
        tuple(values.values()),
    ).fetchone()[0]


@dataclass(frozen=True)
class ArtifactSpec:
    artifact: str
    table: str
    effective_state: str  # the state in which it "takes effect" (final/filed/sent/scheduled...)
    # extra columns needed so that ONLY the approval constraint is violated
    effect_columns: dict[str, str] = field(default_factory=dict)
    # path of human transitions from draft to the effective state (system ones via functions)
    content_column: str = "body"
    make: Callable[[Factory, psycopg.Connection], uuid.UUID] | None = None


def _note(f: Factory, conn: psycopg.Connection) -> uuid.UUID:
    p = f.patient()
    e = f.encounter(p)
    note = f.conn.execute(
        "INSERT INTO notes (patient_id, encounter_id) VALUES (%s, %s) RETURNING id", (p, e)
    ).fetchone()[0]
    n = f.conn.execute(
        "SELECT coalesce(max(version), 0) + 1 FROM note_versions WHERE note_id = %s", (note,)
    ).fetchone()[0]
    return _insert(
        conn,
        "note_versions",
        {
            "note_id": note,
            "patient_id": p,
            "version": n,
            "body": "Synthetic note draft.",
            **AI_PROVENANCE,
        },
    )


def _extracted(f: Factory, conn: psycopg.Connection) -> uuid.UUID:
    p = f.patient()
    doc = f.conn.execute(
        "INSERT INTO documents (patient_id, kind, storage_ref, sha256) "
        "VALUES (%s, 'lab_report', 'synthetic://doc', %s) RETURNING id",
        (p, "a" * 64),
    ).fetchone()[0]
    return _insert(
        conn,
        "extracted_fields",
        {
            "document_id": doc,
            "patient_id": p,
            "field_class": "clinical",
            "field_name": "hba1c",
            "value_text": "7.1",
            "unit": "%",
            "confidence": 0.9,
            "source_region": json.dumps({"page": 1, "bbox": [0.1, 0.1, 0.2, 0.2]}),
            **AI_PROVENANCE,
        },
    )


def _result(f: Factory, conn: psycopg.Connection) -> uuid.UUID:
    return _insert(
        conn,
        "results",
        {
            "patient_id": f.patient(),
            "code": "hba1c",
            "display": "HbA1c",
            "value_numeric": 7.1,
            "unit": "%",
            **AI_PROVENANCE,
        },
    )


def _triage(f: Factory, conn: psycopg.Connection) -> uuid.UUID:
    return _insert(
        conn,
        "triage_results",
        {
            "patient_id": f.patient(),
            "urgency": "routine",
            "rationale": "Synthetic rationale.",
            **AI_PROVENANCE,
        },
    )


def _follow_up(f: Factory, conn: psycopg.Connection) -> uuid.UUID:
    return _insert(
        conn,
        "follow_ups",
        {
            "patient_id": f.patient(),
            "kind": "review",
            "due_date": "2027-01-15",
            "instructions": "Synthetic review.",
            **AI_PROVENANCE,
        },
    )


def _referral(f: Factory, conn: psycopg.Connection) -> uuid.UUID:
    return _insert(
        conn,
        "referrals",
        {
            "patient_id": f.patient(),
            "specialty": "cardiology",
            "reason": "Synthetic reason.",
            "letter_body": "Synthetic letter.",
            **AI_PROVENANCE,
        },
    )


def _message(f: Factory, conn: psycopg.Connection) -> uuid.UUID:
    return _insert(
        conn,
        "patient_messages",
        {
            "patient_id": f.patient(),
            "channel": "web",
            "kind": "after_visit_summary",
            "body_text": "Synthetic summary.",
            **AI_PROVENANCE,
        },
    )


def _template_version(f: Factory, conn: psycopg.Connection) -> uuid.UUID:
    return _insert(
        conn,
        "template_versions",
        {
            "template_id": f.template(),
            "version": 1,
            **template_version_values(),
            "origin": "system",
        },
    )


SPECS: tuple[ArtifactSpec, ...] = (
    ArtifactSpec("note_version", "note_versions", "approved", make=_note),
    ArtifactSpec(
        "extracted_field",
        "extracted_fields",
        "filed",
        {"filed_at": NOW},
        content_column="value_text",
        make=_extracted,
    ),
    ArtifactSpec("result", "results", "approved", content_column="display", make=_result),
    ArtifactSpec(
        "triage_result", "triage_results", "approved", content_column="rationale", make=_triage
    ),
    ArtifactSpec(
        "follow_up",
        "follow_ups",
        "scheduled",
        {"scheduled_at": NOW},
        content_column="instructions",
        make=_follow_up,
    ),
    ArtifactSpec(
        "referral",
        "referrals",
        "issued",
        {"issued_at": NOW},
        content_column="letter_body",
        make=_referral,
    ),
    ArtifactSpec(
        "patient_message",
        "patient_messages",
        "sent",
        {"queued_at": NOW, "gate_result": "'pass'", "gate_checked_at": NOW, "sent_at": NOW},
        content_column="body_text",
        make=_message,
    ),
    ArtifactSpec(
        "template_version",
        "template_versions",
        "approved",
        {
            "guard_verdict": "'safe'",
            "guard_model_id": "'Qwen3Guard-Gen-4B'",
            "guard_checked_at": NOW,
            "guard_content_sha256": "content_sha256",
        },
        make=_template_version,
    ),
)
SPEC_IDS = [s.artifact for s in SPECS]


def approve_ready(su: psycopg.Connection, spec: ArtifactSpec, artifact_id: uuid.UUID) -> None:
    """Satisfy non-approval preconditions (e.g. stage-1 guard verdict for templates)."""
    if spec.artifact == "template_version":
        su.execute("SELECT record_template_guard(%s, 'Qwen3Guard-Gen-4B', 'safe')", (artifact_id,))


def state_of(su: psycopg.Connection, spec: ArtifactSpec, artifact_id: uuid.UUID) -> str:
    return su.execute(
        f"SELECT state FROM {spec.table} WHERE id = %s",  # noqa: S608 - table from SPECS
        (artifact_id,),
    ).fetchone()[0]
