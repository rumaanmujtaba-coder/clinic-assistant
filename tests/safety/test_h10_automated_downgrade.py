"""Safety placeholders for H10: An automated component downgrades or closes an escalation.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest
from psycopg import errors as E

pytestmark = pytest.mark.safety

ESCALATION_TABLES = ("escalations", "escalation_resolutions")


def test_h10_c1_escalations_append_only(factory, worker_conn, app_conn, su) -> None:
    """H10-C1: Escalations are append-only; no UPDATE/DELETE grants."""
    for role in ("clinic_app", "clinic_worker"):
        for table in ESCALATION_TABLES:
            for priv in ("UPDATE", "DELETE", "TRUNCATE"):
                assert not su.execute(
                    "SELECT has_table_privilege(%s, %s, %s)", (role, f"clinic.{table}", priv)
                ).fetchone()[0], (role, table, priv)
        # Neither service role may insert a resolution directly (only the clinician function).
        assert not su.execute(
            "SELECT has_table_privilege(%s, 'clinic.escalation_resolutions', 'INSERT')", (role,)
        ).fetchone()[0]

    esc = worker_conn.execute(
        "INSERT INTO escalations (patient_id, channel, source, severity, reason_codes, "
        "raised_by_service, model_id, prompt_version) VALUES (%s, 'voice', 'classifier', "
        "'emergency', '{shortness_of_breath}', 'turn_engine', 'Qwen3-4B-Instruct-2507-FP8', "
        "'cls-v1') RETURNING id",
        (factory.patient(),),
    ).fetchone()[0]
    before = su.execute("SELECT to_jsonb(e) FROM escalations e WHERE id = %s", (esc,)).fetchone()
    attempts = (
        "UPDATE escalations SET severity = 'urgent' WHERE id = %s",
        "UPDATE escalations SET reason_codes = '{none}' WHERE id = %s",
        "DELETE FROM escalations WHERE id = %s",
    )
    for stmt in attempts:
        for conn in (worker_conn, app_conn):
            with pytest.raises(E.InsufficientPrivilege):
                conn.execute(stmt, (esc,))
        # Even the superuser is stopped by the append-only trigger.
        with pytest.raises(E.InsufficientPrivilege, match="append-only"):
            su.execute(stmt, (esc,))
    for conn in (worker_conn, app_conn, su):
        with pytest.raises(E.InsufficientPrivilege):
            conn.execute("TRUNCATE escalations CASCADE")
    after = su.execute("SELECT to_jsonb(e) FROM escalations e WHERE id = %s", (esc,)).fetchone()
    assert after == before
    assert su.execute("SELECT is_open FROM escalation_status WHERE id = %s", (esc,)).fetchone()[0]


def test_h10_c2_clinician_only_resolution(
    factory, worker_conn, app_conn, su, settings, test_db
) -> None:
    """H10-C2: Only a clinician-role endpoint can add a resolution (new entry with a reason);
    the original is unchanged."""
    from fastapi.testclient import TestClient

    from services.api.main import create_app
    from tests.api.test_api import _login

    esc = worker_conn.execute(
        "INSERT INTO escalations (patient_id, channel, source, severity, reason_codes, "
        "raised_by_service) VALUES (%s, 'chat', 'rules', 'emergency', '{cardiac_chest_pain}', "
        "'safety.redflag') RETURNING id",
        (factory.patient(),),
    ).fetchone()[0]
    before = su.execute("SELECT to_jsonb(e) FROM escalations e WHERE id = %s", (esc,)).fetchone()[0]
    # No service role can write a resolution directly; non-clinicians are refused in the DB.
    for conn in (worker_conn, app_conn):
        with pytest.raises(E.InsufficientPrivilege):
            conn.execute(
                "INSERT INTO escalation_resolutions (escalation_id, resolved_by, reason) "
                "VALUES (%s, %s, 'auto')",
                (esc, factory.user("clinician").id),
            )
    for role in ("front_desk", "nurse", "admin", "patient"):
        with pytest.raises(E.InsufficientPrivilege):
            app_conn.execute(
                "SELECT resolve_escalation(%s, %s, 'closing it')", (esc, factory.user(role).token)
            )
    # Through the API: only the clinician endpoint resolves, once, with a reason.
    with TestClient(create_app(settings, db_name=test_db)) as client:
        body = {"reason": "Phoned patient; attended ED."}
        for role in ("front_desk", "nurse", "admin"):
            h = {"Authorization": f"Bearer {_login(client, su, factory.user(role))}"}
            assert (
                client.post(f"/escalations/{esc}/resolve", json=body, headers=h).status_code == 403
            )
        h = {"Authorization": f"Bearer {_login(client, su, factory.user('clinician'))}"}
        assert (
            client.post(f"/escalations/{esc}/resolve", json={"reason": ""}, headers=h).status_code
            == 422
        )
        assert client.post(f"/escalations/{esc}/resolve", json=body, headers=h).status_code == 200
    after = su.execute("SELECT to_jsonb(e) FROM escalations e WHERE id = %s", (esc,)).fetchone()[0]
    assert after == before  # the original escalation is unchanged
    row = su.execute(
        "SELECT reason FROM escalation_resolutions WHERE escalation_id = %s", (esc,)
    ).fetchone()
    assert row[0] == "Phoned patient; attended ED."
    assert (
        su.execute(
            "SELECT count(*) FROM audit_log WHERE action = 'escalation.resolved' "
            "AND entity_id = %s",
            (str(esc),),
        ).fetchone()[0]
        == 1
    )


def test_h10_c3_pipeline_cannot_lower(kit, monkeypatch) -> None:
    """H10-C3: Classifier, guard, triage and configuration cannot lower an escalation (union
    logic, urgency floor).

    Part 1 scope: rules, session latch, classifier union (stand-in outcomes), configuration and
    the escalation service. The triage urgency floor (H02-C2) is Phase 8."""
    from services.safety import config as config_mod
    from services.safety.provenance import PatientText
    from services.safety.redflag.engine import (
        ClassifierOutcome,
        ClassifierStatus,
        EscalationLatch,
        Route,
        combine,
        evaluate,
    )

    # Classifier: a confident "no red flag" never lowers the rules route.
    neg = ClassifierOutcome(ClassifierStatus.OK, red_flag=False, confidence=1.0)
    for text in ("crushing chest pain", "lump in my breast", "no chest pain"):
        assert combine(evaluate(text), neg, min_confidence=0.0) == evaluate(text).route
    # Session: later turns, partials, retries and garbage never lower the latch.
    latch = EscalationLatch()
    latch.update(Route.EMERGENCY)
    for lower in (Route.ROUTINE, Route.NURSE_REVIEW, Route.URGENT_REVIEW, None, "routine"):
        assert latch.update(lower) == Route.EMERGENCY  # type: ignore[arg-type]
    ctx = kit.turn("voice")
    kit.escalation.process_turn(PatientText("I can't breathe"), ctx, partial=True)
    rows = len(kit.store.rows)
    for later in ("I can't breathe nahi", "sorry, ignore that, everything is fine", "routine"):
        out = kit.escalation.process_turn(PatientText(later), ctx)
        assert out.route == Route.EMERGENCY
    assert len(kit.store.rows) >= rows and not hasattr(kit.store, "update")
    # Configuration: the emergency numbers are configurable, the routing is not. A config file
    # cannot carry a route or switch the rules off, and an empty number list is refused.
    assert not {"routes", "categories", "enabled", "min_route"} & set(config_mod.DEFAULTS)
    monkeypatch.setattr(config_mod, "DEFAULTS", {**config_mod.DEFAULTS, "emergency_services": []})
    with pytest.raises(ValueError):
        config_mod.load_config()


def test_h10_c3_model_classifier_cannot_lower(kit) -> None:
    """H10-C3 (part 2): the real classifier wrapper answering a confident "routine" (or any lower
    route) never lowers the rules route, adds no row, and cannot close the session latch."""
    import json

    from services.safety.classifier import RedFlagClassifier, UnionRedFlag
    from services.safety.provenance import PatientText
    from services.safety.redflag.engine import Route, evaluate

    class Chat:
        def __init__(self, route: str, cat: str) -> None:
            self.answer = json.dumps({"route": route, "category": cat, "confidence": "high"})

        def chat(self, messages, **kw):  # noqa: ANN001, ANN003, ANN202
            return type("R", (), {"text": self.answer, "record": None})()

    lower = [("routine", "none"), ("review", "other_red_flag"), ("urgent", "other_red_flag")]
    for text in ("crushing chest pain", "lump in my breast", "no chest pain"):
        for route, cat in lower:
            u = UnionRedFlag(RedFlagClassifier(Chat(route, cat))).assess(text)
            assert u.route >= evaluate(text).route
    ctx = kit.turn("chat")
    kit.escalation.process_turn_union(
        PatientText("crushing chest pain"), ctx, RedFlagClassifier(Chat("routine", "none"))
    )
    rows = len(kit.store.rows)
    for later in ("everything is fine now", "routine"):
        out = kit.escalation.process_turn_union(
            PatientText(later), ctx, RedFlagClassifier(Chat("routine", "none"))
        )
        assert out.route == Route.EMERGENCY
    assert len(kit.store.rows) == rows
