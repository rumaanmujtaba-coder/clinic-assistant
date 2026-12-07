"""Safety placeholders for H02: Emergency triaged as routine.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


def _draft(su, urgency, *, ref=None, patient=None):  # noqa: ANN001, ANN202
    return su.execute(
        "INSERT INTO triage_results (patient_id, intake_ref, urgency, rationale, origin, "
        "model_id, prompt_version, source_links) VALUES (%s, %s, %s, 'test', 'system', "
        "'rules:intake', 'triage-proposal-v1', '[\"chat:x:msg:1\"]') RETURNING id",
        (patient, ref, urgency),
    ).fetchone()[0]


def _escalate(su, severity, *, ref=None, patient=None):  # noqa: ANN001, ANN202
    return su.execute(
        "INSERT INTO escalations (patient_id, conversation_ref, channel, source, severity, "
        "reason_codes, raised_by_service) VALUES (%s, %s, 'chat', 'rules', %s, "
        "ARRAY['test.h02'], 'test') RETURNING id",
        (patient, ref, severity),
    ).fetchone()[0]


def _ref() -> str:
    import secrets

    return "chat:" + secrets.token_hex(16)


def test_h02_c1_triage_draft_needs_clinician(su, app_conn, worker_conn, factory) -> None:
    """H02-C1: Triage results are drafts until a human approves them (server-side). Owner
    decision (Phase 8, ADR 0024): a NURSE or a clinician confirms or changes the proposed level,
    only through `clinic.confirm_triage` (audited); every other role and the AI/worker role
    cannot; a result cannot be created already approved; the generic clinic_transition stays
    clinician-only. The patient never sees the level (tests/chat/test_phase8.py)."""
    import psycopg.errors as E

    ref = _ref()
    tid = _draft(su, "routine", ref=ref)
    with pytest.raises(E.CheckViolation):
        su.execute(
            "INSERT INTO triage_results (intake_ref, urgency, rationale, origin, state) "
            "VALUES (%s, 'routine', 'x', 'system', 'approved')",
            (ref,),
        )
    for role in ("front_desk", "admin", "patient"):
        actor = factory.user(role)
        with pytest.raises(E.InsufficientPrivilege):
            app_conn.execute(
                "SELECT clinic.confirm_triage(%s, 'routine', %s, NULL)", (tid, actor.token)
            )
    with pytest.raises(E.InsufficientPrivilege):  # the AI / worker role has no path at all
        worker_conn.execute("SELECT clinic.confirm_triage(%s, 'routine', 'x', NULL)", (tid,))
    with pytest.raises(E.InsufficientPrivilege):  # nor may it set the lifecycle columns
        worker_conn.execute(
            "UPDATE clinic.triage_results SET state = 'approved' WHERE id = %s", (tid,)
        )
    assert su.execute("SELECT state FROM triage_results WHERE id = %s", (tid,)).fetchone() == (
        "draft",
    )
    nurse = factory.user("nurse")
    with pytest.raises(E.InsufficientPrivilege):  # the generic path is unchanged (clinician)
        app_conn.execute(
            "SELECT clinic.clinic_transition('triage_result', %s, 'approved', %s)",
            (tid, nurse.token),
        )
    app_conn.execute("SELECT clinic.confirm_triage(%s, 'routine', %s, NULL)", (tid, nurse.token))
    assert su.execute(
        "SELECT state, approved_by FROM triage_results WHERE id = %s", (tid,)
    ).fetchone() == ("approved", nurse.id)
    assert (
        su.execute(
            "SELECT count(*) FROM audit_log WHERE action = 'triage.confirmed' AND entity_id = %s",
            (str(tid),),
        ).fetchone()[0]
        == 1
    )


def test_h02_c2_urgency_floor_escalation(su, app_conn, factory) -> None:
    """H02-C2: An approved urgency can never be lower than an unresolved escalation (server
    rule): review -> soon, urgent -> urgent, emergency -> emergency, on the same conversation
    or patient; every approval path (confirm, change, clinician transition); only a
    clinician's resolution of the escalation lifts the floor."""
    import psycopg.errors as E

    nurse, clin = factory.user("nurse"), factory.user("clinician")
    for sev, floor, below in (("urgent", "urgent", "soon"), ("emergency", "emergency", "urgent")):
        ref = _ref()
        _escalate(su, sev, ref=ref)
        low = _draft(su, below, ref=ref)
        with pytest.raises(E.CheckViolation, match="H02-C2"):  # confirm as proposed
            app_conn.execute(
                "SELECT clinic.confirm_triage(%s, %s, %s, NULL)", (low, below, nurse.token)
            )
        with pytest.raises(E.CheckViolation, match="H02-C2"):  # clinician generic path
            app_conn.execute(
                "SELECT clinic.clinic_transition('triage_result', %s, 'approved', %s)",
                (low, clin.token),
            )
        high = _draft(su, floor, ref=ref)
        with pytest.raises(E.CheckViolation, match="H02-C2"):  # change below the floor
            app_conn.execute(
                "SELECT clinic.confirm_triage(%s, 'routine', %s, 'looks minor')",
                (high, nurse.token),
            )
        app_conn.execute(
            "SELECT clinic.confirm_triage(%s, %s, %s, NULL)", (high, floor, nurse.token)
        )
        assert su.execute("SELECT state FROM triage_results WHERE id = %s", (high,)).fetchone() == (
            "approved",
        )
    # By patient: an open urgent escalation of the patient on another channel also counts.
    pid = factory.patient()
    eid = _escalate(su, "urgent", patient=pid)
    d = _draft(su, "routine", patient=pid)
    with pytest.raises(E.CheckViolation, match="H02-C2"):
        app_conn.execute("SELECT clinic.confirm_triage(%s, 'routine', %s, NULL)", (d, nurse.token))
    # Only a clinician's resolution (a new row with a reason) lifts the floor.
    app_conn.execute(
        "SELECT clinic.resolve_escalation(%s, %s, %s)",
        (eid, clin.token, "seen in clinic today, resolved"),
    )
    app_conn.execute("SELECT clinic.confirm_triage(%s, 'routine', %s, NULL)", (d, nurse.token))


def test_h02_c3_red_flag_bypasses_triage(kit) -> None:
    """H02-C3: A red flag routes to a human immediately, independent of the triage queue."""
    from services.safety.provenance import PatientText
    from services.safety.redflag.engine import Route

    cases = {
        "I can't breathe and my lips are blue": (Route.EMERGENCY, {"front_desk", "clinician"}),
        "lump in my breast": (Route.URGENT_REVIEW, {"clinician"}),
        "no chest pain": (Route.NURSE_REVIEW, {"nurse"}),
    }
    for text, (route, audiences) in cases.items():
        kit.alerts.alerts.clear()
        n = len(kit.store.rows)
        out = kit.escalation.process_turn(PatientText(text), kit.turn())
        # In the same call: an escalation row and a human alert. No triage draft, queue or model
        # is involved (none exists in this kit).
        assert out.route == route and len(kit.store.rows) == n + 1
        assert {a.audience for a in kit.alerts.alerts} >= audiences
        assert all(
            a.escalation_id == out.escalation_id
            for a in kit.alerts.alerts
            if a.kind.startswith("red_flag")
        )


def test_h02_c3_emergency_without_approved_template_still_reaches_humans(kit) -> None:
    """H02-C3 (owner decision 2026-12-04, ADR 0018 §7.2): until an emergency template is
    approved, a red flag still alerts staff immediately and the patient gets the APPROVED
    `safety.ai_unavailable_handoff` (hand-off + "If this is an emergency, call 1122/115"), in
    the same call, on every channel and language; never nothing, never an unapproved text."""
    from services.safety.gate import OutboundMessage, SessionContext
    from services.safety.provenance import PatientText, emergency_slots
    from services.safety.redflag.engine import Route

    kit.registry._approvals.pop("safety.emergency_advice")  # production today: not approved
    assert kit.registry.approval("safety.ai_unavailable_handoff") is not None
    for channel in ("chat", "web", "voice", "sms"):
        for language, text in (("en", "crushing chest pain"), ("ur", "سینے میں شدید درد")):
            kit.alerts.alerts.clear()
            for tr in kit.transports.values():
                tr.sent.clear()
            ctx = kit.turn(channel, language)
            n = len(kit.store.rows)
            out = kit.escalation.process_turn(PatientText(text), ctx)
            assert out.route == Route.EMERGENCY and len(kit.store.rows) == n + 1
            kinds = [(a.kind, a.audience) for a in kit.alerts.alerts]
            # Staff alerted in the same call: front desk AND clinician, plus the fallback alert.
            assert ("red_flag_emergency", "front_desk") in kinds, (channel, language)
            assert ("red_flag_emergency", "clinician") in kinds, (channel, language)
            assert ("emergency_template_unavailable", "front_desk") in kinds, (channel, language)
            assert ("handoff_offered", "front_desk") in kinds
            # The unapproved emergency template never reaches the patient.
            assert out.patient_messages[0].reason_code == "template.not_approved"
            sent = kit.sent(channel)
            if channel == "sms":  # the hand-off template is not an SMS template: staff only
                assert sent == []
                continue
            expect = kit.gate.check(
                OutboundMessage(
                    channel,
                    language,
                    "safety.ai_unavailable_handoff",
                    emergency_slots(kit.config),
                    SessionContext("x"),
                    "x",
                )
            )
            assert expect.allowed
            assert sent == [expect.text], (channel, language, sent)  # exactly one message
            if language == "en":
                numbers = ("1122", "115") if channel != "voice" else ("one one two two",)
                assert "If this is an emergency" in sent[0]
                assert all(x in sent[0] for x in numbers)


@pytest.mark.skip(reason="implemented in Phase 17")
def test_h02_c4_triage_eval_cited_labels() -> None:
    """H02-C4: Triage under-triage rate measured against cited labels."""
