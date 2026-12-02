"""draft -> approved enforced IN THE DATABASE for every clinical artifact (CLAUDE.md rule 3)."""

from __future__ import annotations

import json

import psycopg
import pytest
from psycopg import errors as E

from tests.artifacts import SPEC_IDS, SPECS, ArtifactSpec, approve_ready, state_of
from tests.conftest import template_version_values

TRANSITION = "SELECT clinic_transition(%s, %s, %s, %s, %s)"


@pytest.mark.parametrize("spec", SPECS, ids=SPEC_IDS)
def test_cannot_insert_in_effective_state(spec: ArtifactSpec, factory, worker_conn, su) -> None:
    draft = spec.make(factory, worker_conn)
    assert state_of(su, spec, draft) == "draft"
    with pytest.raises(E.CheckViolation, match="must be created as draft"):
        su.execute(
            f"INSERT INTO {spec.table} SELECT (jsonb_populate_record(NULL::{spec.table}, "  # noqa: S608
            f"to_jsonb(t) || jsonb_build_object('id', gen_random_uuid(), 'state', %s::text))).* "
            f"FROM {spec.table} t WHERE id = %s",
            (spec.effective_state, draft),
        )


@pytest.mark.parametrize("spec", SPECS, ids=SPEC_IDS)
@pytest.mark.parametrize("role_conn", ["app_conn", "worker_conn"])
def test_service_roles_cannot_write_lifecycle_directly(
    spec: ArtifactSpec, role_conn: str, factory, request, su
) -> None:
    conn = request.getfixturevalue(role_conn)
    clinician = factory.user("clinician")
    draft = spec.make(factory, conn)
    extra = "".join(f", {k} = {v}" for k, v in spec.effect_columns.items())
    with pytest.raises(E.InsufficientPrivilege, match="only through the approval functions"):
        conn.execute(
            f"UPDATE {spec.table} SET state = %s, approved_by = %s, "  # noqa: S608
            f"approved_at = clock_timestamp(){extra} WHERE id = %s",
            (spec.effective_state, clinician.id, draft),
        )
    assert state_of(su, spec, draft) == "draft"


@pytest.mark.parametrize("spec", SPECS, ids=SPEC_IDS)
def test_check_constraint_blocks_effective_state_without_approver(
    spec: ArtifactSpec, factory, worker_conn, tx_su
) -> None:
    """Backstop: even a superuser with every trigger disabled cannot reach the effective state
    without approved_by and approved_at."""
    draft = spec.make(factory, worker_conn)
    tx_su.execute("SET LOCAL session_replication_role = replica")
    extra = "".join(f", {k} = {v}" for k, v in spec.effect_columns.items())
    with pytest.raises(E.CheckViolation, match=f"{spec.table}_effective_needs_approval"):
        tx_su.execute(
            f"UPDATE {spec.table} SET state = %s{extra} WHERE id = %s",  # noqa: S608
            (spec.effective_state, draft),
        )


@pytest.mark.parametrize("spec", SPECS, ids=SPEC_IDS)
@pytest.mark.parametrize("role", ["front_desk", "nurse", "admin", "patient"])
def test_non_clinician_cannot_approve(spec, role, factory, worker_conn, app_conn, su) -> None:
    draft = spec.make(factory, worker_conn)
    approve_ready(su, spec, draft)
    actor = factory.user(role)
    with pytest.raises(E.InsufficientPrivilege):
        app_conn.execute(TRANSITION, (spec.artifact, draft, "approved", actor.token, None))
    assert state_of(su, spec, draft) == "draft"


@pytest.mark.parametrize("spec", SPECS, ids=SPEC_IDS)
def test_clinician_approval_is_recorded_and_audited(spec, factory, worker_conn, app_conn, su):
    draft = spec.make(factory, worker_conn)
    approve_ready(su, spec, draft)
    clinician = factory.user("clinician")
    app_conn.execute(TRANSITION, (spec.artifact, draft, "approved", clinician.token, None))
    row = su.execute(
        f"SELECT state, approved_by, approved_at IS NOT NULL FROM {spec.table} WHERE id = %s",  # noqa: S608
        (draft,),
    ).fetchone()
    assert row == ("approved", clinician.id, True)
    audit = su.execute(
        "SELECT actor_id, details->>'from', details->>'to' FROM audit_log "
        "WHERE entity_type = %s AND entity_id = %s AND action = 'artifact.approved'",
        (spec.artifact, str(draft)),
    ).fetchone()
    assert audit == (str(clinician.id), "draft", "approved")


@pytest.mark.parametrize("spec", SPECS, ids=SPEC_IDS)
def test_expired_or_forged_session_cannot_approve(spec, factory, worker_conn, app_conn, su):
    draft = spec.make(factory, worker_conn)
    approve_ready(su, spec, draft)
    clinician = factory.user("clinician")
    su.execute("UPDATE auth_sessions SET revoked_at = now() WHERE user_id = %s", (clinician.id,))
    for token in (clinician.token, "forged-token", None):
        with pytest.raises(E.InvalidAuthorizationSpecification):
            app_conn.execute(TRANSITION, (spec.artifact, draft, "approved", token, None))
    assert state_of(su, spec, draft) == "draft"


def test_humans_cannot_jump_a_draft_to_an_effect(factory, worker_conn, app_conn, su) -> None:
    clinician = factory.user("clinician")
    for spec in SPECS:
        if spec.effective_state == "approved":
            continue
        draft = spec.make(factory, worker_conn)
        with pytest.raises(E.CheckViolation, match="not available to a human actor"):
            app_conn.execute(
                TRANSITION, (spec.artifact, draft, spec.effective_state, clinician.token, None)
            )
        assert state_of(su, spec, draft) == "draft"


def test_rejection_needs_a_reason(factory, worker_conn, app_conn, su) -> None:
    spec = SPECS[0]
    draft = spec.make(factory, worker_conn)
    clinician = factory.user("clinician")
    with pytest.raises(E.CheckViolation):
        app_conn.execute(TRANSITION, (spec.artifact, draft, "rejected", clinician.token, " "))
    app_conn.execute(TRANSITION, (spec.artifact, draft, "rejected", clinician.token, "Wrong pt."))
    assert state_of(su, spec, draft) == "rejected"


# --- specific effects ---------------------------------------------------------------------------


def test_extracted_clinical_field_needs_clinician_and_files(factory, worker_conn, app_conn, su):
    spec = next(s for s in SPECS if s.artifact == "extracted_field")
    draft = spec.make(factory, worker_conn)
    front_desk = factory.user("front_desk")
    with pytest.raises(E.InsufficientPrivilege, match="clinical fields need a clinician"):
        app_conn.execute(TRANSITION, ("extracted_field", draft, "approved", front_desk.token, None))
    clinician = factory.user("clinician")
    app_conn.execute(TRANSITION, ("extracted_field", draft, "approved", clinician.token, None))
    app_conn.execute(TRANSITION, ("extracted_field", draft, "filed", clinician.token, None))
    assert su.execute(
        "SELECT state, filed_at IS NOT NULL FROM extracted_fields WHERE id = %s", (draft,)
    ).fetchone() == ("filed", True)


def test_document_cannot_be_filed_with_pending_fields(factory, worker_conn, app_conn, su):
    spec = next(s for s in SPECS if s.artifact == "extracted_field")
    draft = spec.make(factory, worker_conn)
    doc = su.execute("SELECT document_id FROM extracted_fields WHERE id = %s", (draft,)).fetchone()[
        0
    ]
    clinician = factory.user("clinician")
    with pytest.raises(E.CheckViolation, match="not yet filed or rejected"):
        app_conn.execute(
            "UPDATE documents SET status = 'filed', filed_by = %s, filed_at = now() WHERE id = %s",
            (clinician.id, doc),
        )


def test_new_note_version_supersedes_previous(factory, worker_conn, app_conn, su) -> None:
    spec = SPECS[0]
    clinician = factory.user("clinician")
    v1 = spec.make(factory, worker_conn)
    app_conn.execute(TRANSITION, ("note_version", v1, "approved", clinician.token, None))
    note, patient = su.execute(
        "SELECT note_id, patient_id FROM note_versions WHERE id = %s", (v1,)
    ).fetchone()
    v2 = worker_conn.execute(
        "INSERT INTO note_versions (note_id, patient_id, version, body, origin, created_by) "
        "VALUES (%s, %s, 2, 'Corrected synthetic note.', 'staff', %s) RETURNING id",
        (note, patient, clinician.id),
    ).fetchone()[0]
    app_conn.execute(TRANSITION, ("note_version", v2, "approved", clinician.token, None))
    assert state_of(su, spec, v1) == "superseded"
    assert state_of(su, spec, v2) == "approved"


def test_clinical_message_flow_and_gate(factory, worker_conn, app_conn, su) -> None:
    spec = next(s for s in SPECS if s.artifact == "patient_message")
    msg = spec.make(factory, worker_conn)
    with pytest.raises(E.InsufficientPrivilege, match="approved by a clinician"):
        worker_conn.execute("SELECT queue_patient_message(%s)", (msg,))
    with pytest.raises(E.CheckViolation, match="only a queued message"):
        worker_conn.execute("SELECT record_gate_result(%s, 'pass', 'ok')", (msg,))
    with pytest.raises(E.InsufficientPrivilege, match="outbox"):
        worker_conn.execute(
            "INSERT INTO outbox (patient_message_id, channel) VALUES (%s, 'web')", (msg,)
        )
    clinician = factory.user("clinician")
    app_conn.execute(TRANSITION, ("patient_message", msg, "approved", clinician.token, None))
    worker_conn.execute("SELECT queue_patient_message(%s)", (msg,))
    worker_conn.execute(
        "INSERT INTO outbox (patient_message_id, channel) VALUES (%s, 'web')", (msg,)
    )
    assert (
        worker_conn.execute("SELECT record_gate_result(%s, 'pass', 'ok')", (msg,)).fetchone()[0]
        == "pass"
    )
    assert state_of(su, spec, msg) == "sent"


def test_gate_block_means_not_sent(factory, worker_conn, app_conn, su) -> None:
    spec = next(s for s in SPECS if s.artifact == "patient_message")
    msg = spec.make(factory, worker_conn)
    clinician = factory.user("clinician")
    app_conn.execute(TRANSITION, ("patient_message", msg, "approved", clinician.token, None))
    worker_conn.execute("SELECT queue_patient_message(%s)", (msg,))
    for result in ("block", "error", "garbage"):
        if state_of(su, spec, msg) != "queued":
            break
        worker_conn.execute("SELECT record_gate_result(%s, %s, 'guard.hit')", (msg, result))
    row = su.execute(
        "SELECT state, gate_result, sent_at FROM patient_messages WHERE id = %s", (msg,)
    ).fetchone()
    assert row == ("blocked", "block", None)


def test_template_render_flow_and_sms_mock(factory, worker_conn, app_conn, su) -> None:
    tpl = factory.template()
    v1 = template_version_values(
        "Appointment {date} {time}.", {"date": "date", "time": "time"}, ("sms",), "none"
    )
    tv1 = worker_conn.execute(
        "INSERT INTO template_versions (template_id, version, body, slot_schema, forms, "
        "channels, phi_level, origin) VALUES (%s, 1, %s, %s, %s, %s, %s, 'system') RETURNING id",
        (tpl, *v1.values()),
    ).fetchone()[0]
    patient = factory.patient()
    msg = worker_conn.execute(
        "INSERT INTO patient_messages (patient_id, channel, kind, template_version_id, "
        "slot_values, origin) VALUES (%s, 'sms', 'template', %s, %s, 'system') RETURNING id",
        (patient, tv1, json.dumps({"date": "2027-01-15", "time": "10:30"})),
    ).fetchone()[0]

    with pytest.raises(E.InsufficientPrivilege, match="not approved and current"):
        worker_conn.execute("SELECT queue_patient_message(%s)", (msg,))

    clinician = factory.user("clinician")
    # Stage 1 guard first: approval without a 'safe' verdict is refused by the CHECK.
    with pytest.raises(E.CheckViolation, match="template_versions_guard_before_approval"):
        app_conn.execute(TRANSITION, ("template_version", tv1, "approved", clinician.token, None))
    worker_conn.execute("SELECT record_template_guard(%s, 'Qwen3Guard-Gen-4B', 'unsafe')", (tv1,))
    with pytest.raises(E.CheckViolation):
        app_conn.execute(TRANSITION, ("template_version", tv1, "approved", clinician.token, None))
    worker_conn.execute("SELECT record_template_guard(%s, 'Qwen3Guard-Gen-4B', 'safe')", (tv1,))
    # Editing the draft afterwards wipes the verdict.
    app_conn.execute(
        "UPDATE template_versions SET body = body || ' ', "
        "forms = jsonb_set(forms, '{en,display}', to_jsonb(body || ' ')) WHERE id = %s",
        (tv1,),
    )
    assert (
        su.execute("SELECT guard_verdict FROM template_versions WHERE id = %s", (tv1,)).fetchone()[
            0
        ]
        is None
    )
    worker_conn.execute("SELECT record_template_guard(%s, 'Qwen3Guard-Gen-4B', 'safe')", (tv1,))
    app_conn.execute(TRANSITION, ("template_version", tv1, "approved", clinician.token, None))

    # Not yet gated: the mock SMS adapter refuses it.
    worker_conn.execute("SELECT queue_patient_message(%s)", (msg,))
    with pytest.raises(E.InsufficientPrivilege, match="passed the output gate"):
        worker_conn.execute(
            "INSERT INTO sms_mock_outbox (patient_message_id, to_number, template_key, "
            "rendered_text) VALUES (%s, '+920000000001', 'k', 'Appointment.')",
            (msg,),
        )
    assert su.execute(
        "SELECT state, approved_by FROM patient_messages WHERE id = %s", (msg,)
    ).fetchone() == ("queued", clinician.id)

    # A newer approved version supersedes v1; gating the v1 render now blocks it.
    v2 = template_version_values("Appointment {date}.", {"date": "date"}, ("sms",), "none")
    tv2 = worker_conn.execute(
        "INSERT INTO template_versions (template_id, version, body, slot_schema, forms, "
        "channels, phi_level, origin) VALUES (%s, 2, %s, %s, %s, %s, %s, 'system') RETURNING id",
        (tpl, *v2.values()),
    ).fetchone()[0]
    worker_conn.execute("SELECT record_template_guard(%s, 'Qwen3Guard-Gen-4B', 'safe')", (tv2,))
    app_conn.execute(TRANSITION, ("template_version", tv2, "approved", clinician.token, None))
    assert (
        worker_conn.execute("SELECT record_gate_result(%s, 'pass', 'ok')", (msg,)).fetchone()[0]
        == "block"
    )
    assert su.execute(
        "SELECT state, gate_reason_code FROM patient_messages WHERE id = %s", (msg,)
    ).fetchone() == ("blocked", "template.not_current")


def test_ai_drafts_must_carry_provenance(factory, worker_conn) -> None:
    patient = factory.patient()
    with pytest.raises(E.CheckViolation, match="triage_results_ai_provenance"):
        worker_conn.execute(
            "INSERT INTO triage_results (patient_id, urgency, rationale, origin) "
            "VALUES (%s, 'routine', 'x', 'ai')",
            (patient,),
        )


def test_artifact_rows_cannot_be_deleted(factory, worker_conn, su) -> None:
    spec = SPECS[0]
    draft = spec.make(factory, worker_conn)
    with pytest.raises(E.InsufficientPrivilege):
        worker_conn.execute("DELETE FROM note_versions WHERE id = %s", (draft,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="never deleted"):
        su.execute("DELETE FROM note_versions WHERE id = %s", (draft,))
