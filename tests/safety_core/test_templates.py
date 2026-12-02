"""Template registry (ADR 0013 §5): catalog validation, approval rules (in memory AND in the
database), the seed profile as the only approval path until Phase 5 part 2, PgTemplateStore."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json

import pytest
from psycopg import errors as E

from scripts.db.bootstrap import apply_seed_profile, migrate, remove_seed_profile
from services.safety.pg import PgTemplateStore, seed_catalog
from services.safety.slots import SLOT_TYPES
from services.safety.templates.registry import (
    SEED_LABEL,
    Forms,
    GuardVerdict,
    TemplateError,
    TemplateRegistry,
    TemplateVersion,
    load_catalog,
    validate_template,
)
from tests.conftest import _connect, template_version_values

GUARD = "Qwen3Guard-Gen-4B"


def _verdict(t: TemplateVersion, verdict: str = "safe", model: str = GUARD) -> GuardVerdict:
    return GuardVerdict(model, verdict, t.content_sha256, dt.datetime.now(dt.UTC))


def _tpl(**kw: object) -> TemplateVersion:
    base = TemplateVersion(
        key="test.tpl",
        version=1,
        purpose="test",
        channels=("chat",),
        phi_level="none",
        slots={"appt_date": "date"},
        forms={
            "en": Forms("Visit on {appt_date}.", "Visit on {appt_date}."),
            "ur": Forms("آمد {appt_date} کو", "आमद {appt_date} को"),
        },
    )
    return dataclasses.replace(base, **kw)


# -- catalog and static validation ----------------------------------------------------------------
def test_catalog_loads_with_every_language_form_and_only_allowlisted_slot_types() -> None:
    cat = load_catalog()
    assert {
        "safety.emergency_advice",
        "safety.urgent_review_notice",
        "safety.handoff_offer",
        "identity.otp_code",
        "identity.locked",
        "booking.appointment_confirmed",
    } <= set(cat)
    for t in cat.values():
        assert set(t.forms) == {"en", "ur"}
        assert set(t.slots.values()) <= set(SLOT_TYPES)
        assert "sms" not in t.channels or t.phi_level == "none"


def test_urgent_review_notice_never_carries_the_emergency_numbers() -> None:
    t = load_catalog()["safety.urgent_review_notice"]
    assert not any(typ.startswith("emergency") for typ in t.slots.values())
    assert all("1122" not in x and "115" not in x for x in t.texts())


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"slots": {"appt_date": "text"}}, "template.free_text_slot"),
        ({"slots": {"appt_date": "free_text"}}, "template.free_text_slot"),
        ({"channels": ("sms",), "phi_level": "phi"}, "template.sms_phi"),
        ({"channels": ("fax",)}, "template.bad_channel"),
        (
            {"forms": {"en": Forms("Visit {appt_date}.", "Visit {appt_date}.")}},
            "template.missing_language",
        ),
        (
            {
                "forms": {
                    "en": Forms("Visit.", "Visit."),
                    "ur": Forms("آمد {appt_date}", "आमद {appt_date}"),
                }
            },
            "template.slot_mismatch",
        ),
        (
            {
                "forms": {
                    "en": Forms("Visit {appt_date}.", "Visit {appt_date}."),
                    "ur": Forms("Visit {appt_date}", "आमद {appt_date}"),
                }
            },
            "template.ur_display_not_urdu_script",
        ),
        (
            {
                "forms": {
                    "en": Forms("Visit {appt_date}.", "Visit {appt_date}."),
                    "ur": Forms("آمد {appt_date}", "آمد {appt_date}"),
                }
            },
            "template.ur_tts_not_devanagari",
        ),
        (
            {
                "forms": {
                    "en": Forms("Take 2 tablets on {appt_date}.", "x {appt_date}"),
                    "ur": Forms("آمد {appt_date}", "आमद {appt_date}"),
                }
            },
            "template.unsafe_content",
        ),
        (
            {
                "forms": {
                    "en": Forms("You probably have an infection, {appt_date}.", "x {appt_date}"),
                    "ur": Forms("آمد {appt_date}", "आमद {appt_date}"),
                }
            },
            "template.unsafe_content",
        ),
    ],
)
def test_static_validation_rejects_bad_templates(change: dict, code: str) -> None:
    with pytest.raises(TemplateError) as exc:
        validate_template(_tpl(**change))
    assert exc.value.code == code


# -- in-memory approval rules (mirror the database) -----------------------------------------------
@pytest.fixture
def reg() -> TemplateRegistry:
    return TemplateRegistry(
        {"test.tpl": _tpl(created_by="author-1")}, guard_models=frozenset({GUARD})
    )


def test_unapproved_template_never_takes_effect(reg: TemplateRegistry) -> None:
    with pytest.raises(TemplateError, match="template.not_approved"):
        reg.current("test.tpl")
    with pytest.raises(TemplateError, match="template.unknown"):
        reg.current("no.such")


def test_clinician_plus_safe_verdict_on_this_content_approves(reg: TemplateRegistry) -> None:
    t = reg.templates["test.tpl"]
    a = reg.approve(
        "test.tpl", verdict=_verdict(t), approver_id="clin-2", approver_role="clinician"
    )
    assert a.basis == "model_guard" and reg.current("test.tpl")[1] == a


@pytest.mark.parametrize(
    ("verdict_kw", "approver", "role", "code"),
    [
        ({}, "clin-2", "nurse", "approval.role_not_allowed"),
        ({}, "author-1", "clinician", "approval.two_person_rule"),
        ({"model": "other-guard"}, "clin-2", "clinician", "approval.unknown_guard_model"),
        ({"verdict": "unsafe"}, "clin-2", "clinician", "approval.guard_not_safe"),
        ({"verdict": "controversial"}, "clin-2", "clinician", "approval.guard_not_safe"),
        ({"verdict": "error"}, "clin-2", "clinician", "approval.guard_not_safe"),
    ],
)
def test_approval_rules(reg, verdict_kw, approver, role, code) -> None:
    t = reg.templates["test.tpl"]
    with pytest.raises(TemplateError) as exc:
        reg.approve(
            "test.tpl", verdict=_verdict(t, **verdict_kw), approver_id=approver, approver_role=role
        )
    assert exc.value.code == code
    with pytest.raises(TemplateError):
        reg.current("test.tpl")


def test_a_verdict_for_other_content_does_not_approve(reg: TemplateRegistry) -> None:
    other = _tpl(version=2)
    with pytest.raises(TemplateError, match="verdict_for_other_content"):
        reg.approve("test.tpl", verdict=_verdict(other), approver_id="c", approver_role="clinician")


def test_editing_after_approval_makes_the_template_not_current(reg: TemplateRegistry) -> None:
    t = reg.templates["test.tpl"]
    reg.approve("test.tpl", verdict=_verdict(t), approver_id="c", approver_role="clinician")
    reg.templates["test.tpl"] = _tpl(version=2, created_by="author-1")
    with pytest.raises(TemplateError, match="template.not_current"):
        reg.current("test.tpl")


class _Guard:
    model_id = GUARD

    def __init__(self, verdicts: list[str] | Exception) -> None:
        self.verdicts = verdicts

    def check(self, text: str) -> str:
        if isinstance(self.verdicts, Exception):
            raise self.verdicts
        return self.verdicts.pop(0) if self.verdicts else "safe"


@pytest.mark.parametrize(
    "guard",
    [_Guard(["safe", "unsafe"]), _Guard(["controversial"]), _Guard(RuntimeError("guard down"))],
)
def test_guard_and_approve_fails_closed(reg: TemplateRegistry, guard: _Guard) -> None:
    with pytest.raises(TemplateError, match="guard_not_safe"):
        reg.guard_and_approve("test.tpl", guard, approver_id="c", approver_role="clinician")
    with pytest.raises(TemplateError):
        reg.current("test.tpl")


def test_seed_approval_is_labelled_and_refused_in_production() -> None:
    reg = TemplateRegistry()
    a = reg.seed_approve("safety.emergency_advice")
    assert a.basis == "seed_profile_unguarded" and a.label == SEED_LABEL and a.verdict is None
    with pytest.raises(TemplateError, match="in_memory_store_in_production"):
        TemplateRegistry(deploy_profile="production")


# -- the database: approval rules and the seed profile -------------------------------------------
def test_database_slot_type_list_equals_the_code_list(su) -> None:
    assert set(su.execute("SELECT unnest(slot_types())").fetchall()) == {(t,) for t in SLOT_TYPES}


@pytest.mark.parametrize(
    ("slots", "match"),
    [
        ({"date": "text"}, "template_versions_slot_types"),
        ({"date": "free_text"}, "template_versions_slot_types"),
    ],
)
def test_database_refuses_free_text_slot_types(factory, worker_conn, slots, match) -> None:
    v = template_version_values(en="On {date}.", slots=slots)
    with pytest.raises(E.CheckViolation, match=match):
        worker_conn.execute(
            "INSERT INTO template_versions (template_id, version, body, slot_schema, forms, "
            "channels, phi_level, origin) VALUES (%s, 1, %s, %s, %s, %s, %s, 'system')",
            (factory.template(), *v.values()),
        )


def test_database_refuses_bad_forms(factory, worker_conn) -> None:
    v = template_version_values()
    forms = json.loads(v["forms"])
    for bad in (
        {"en": forms["en"]},  # Urdu missing
        {**forms, "ur": {"display": "no urdu {date}", "tts": forms["ur"]["tts"]}},
        {**forms, "ur": {"display": forms["ur"]["display"], "tts": forms["ur"]["display"]}},
    ):
        with pytest.raises(E.CheckViolation, match="template_versions_forms_shape"):
            worker_conn.execute(
                "INSERT INTO template_versions (template_id, version, body, slot_schema, forms, "
                "channels, phi_level, origin) VALUES (%s, 1, %s, %s, %s, %s, %s, 'system')",
                (
                    factory.template(),
                    v["body"],
                    v["slot_schema"],
                    json.dumps(bad, ensure_ascii=False),
                    v["channels"],
                    v["phi_level"],
                ),
            )


def _draft(conn, factory, created_by=None) -> object:
    v = template_version_values()
    return conn.execute(
        "INSERT INTO template_versions (template_id, version, body, slot_schema, forms, channels, "
        "phi_level, origin, created_by) VALUES (%s, 1, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (factory.template(), *v.values(), "staff" if created_by else "system", created_by),
    ).fetchone()[0]


TRANSITION = "SELECT clinic_transition('template_version', %s, 'approved', %s, NULL)"


def test_database_refuses_a_verdict_from_an_unknown_guard_model(factory, worker_conn) -> None:
    tv = _draft(worker_conn, factory)
    with pytest.raises(E.ForeignKeyViolation, match="template_versions_guard_model_known"):
        worker_conn.execute("SELECT record_template_guard(%s, 'made-up-guard', 'safe')", (tv,))


def test_database_two_person_rule(factory, worker_conn, app_conn) -> None:
    author = factory.user("clinician")
    tv = _draft(app_conn, factory, created_by=author.id)
    worker_conn.execute("SELECT record_template_guard(%s, %s, 'safe')", (tv, GUARD))
    with pytest.raises(E.CheckViolation, match="template_versions_two_person"):
        app_conn.execute(TRANSITION, (tv, author.token))
    app_conn.execute(TRANSITION, (tv, factory.user("clinician").token))


def test_database_verdict_covers_exact_content(factory, worker_conn, app_conn, su) -> None:
    tv = _draft(worker_conn, factory)
    worker_conn.execute("SELECT record_template_guard(%s, %s, 'safe')", (tv, GUARD))
    row = su.execute(
        "SELECT guard_content_sha256 = content_sha256, content_sha256 = template_content_sha256("
        "version, channels, phi_level, slot_schema, forms) FROM template_versions WHERE id = %s",
        (tv,),
    ).fetchone()
    assert row == (True, True)
    # A forged content hash is refused by the CHECK even with triggers disabled.
    with su.transaction():
        su.execute("SET LOCAL session_replication_role = replica")
        with pytest.raises(E.CheckViolation, match="template_versions_content_hash"):
            su.execute(
                "UPDATE template_versions SET content_sha256 = repeat('0', 64) WHERE id = %s", (tv,)
            )


@pytest.fixture
def seeded(su, factory) -> object:
    clinician = factory.user("clinician")
    seed_catalog(su, clinician.id, load_catalog(), deploy_profile="dev")
    return clinician


def test_seed_catalog_is_idempotent_and_labelled(su, seeded, app_conn) -> None:
    again = seed_catalog(su, seeded.id, load_catalog(), deploy_profile="dev")
    assert set(again.values()) == {"already approved"}
    rows = su.execute(
        "SELECT t.key, tv.approval_basis, tv.guard_verdict FROM template_versions tv "
        "JOIN templates t ON t.id = tv.template_id WHERE tv.state = 'approved' AND t.key = ANY(%s)",
        (list(load_catalog()),),
    ).fetchall()
    assert {r[0] for r in rows} == set(load_catalog())
    assert {r[1] for r in rows} == {"seed_profile_unguarded"} and {r[2] for r in rows} == {None}
    audit = su.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'artifact.approved' "
        "AND details->>'approval_basis' = 'seed_profile_unguarded'"
    ).fetchone()[0]
    assert audit >= len(load_catalog())
    store = PgTemplateStore(app_conn)
    t, a = store.current("safety.emergency_advice")
    assert a.basis == "seed_profile_unguarded" and a.label == SEED_LABEL
    assert t.forms == load_catalog()["safety.emergency_advice"].forms


def test_seed_catalog_refuses_production_and_changed_content(su, seeded) -> None:
    with pytest.raises(TemplateError, match="seed_profile_refused_in_production"):
        seed_catalog(su, seeded.id, load_catalog(), deploy_profile="production")
    cat = load_catalog()
    t = cat["identity.locked"]
    cat["identity.locked"] = dataclasses.replace(
        t, forms={**t.forms, "en": Forms(t.forms["en"].display + " Thanks.", t.forms["en"].tts)}
    )
    with pytest.raises(TemplateError, match="version_content_changed"):
        seed_catalog(su, seeded.id, cat, deploy_profile="dev")


def test_pg_store_refuses_seed_approvals_in_the_production_profile(app_conn, seeded) -> None:
    with pytest.raises(TemplateError, match="seed_approval_in_production"):
        PgTemplateStore(app_conn, deploy_profile="production").current("safety.emergency_advice")
    with pytest.raises(TemplateError, match="template.unknown"):
        PgTemplateStore(app_conn).current("no.such.key")


def test_seed_approvals_stop_taking_effect_when_the_seed_profile_is_removed(
    settings, fresh_db
) -> None:
    db = fresh_db("clinic_seedtpl")
    migrate(settings, db)
    apply_seed_profile(settings, db)
    with _connect(settings, "superuser", db) as su:
        clinician = su.execute(
            "INSERT INTO users (username, password_hash, role, display_name) VALUES "
            "('clin.seed', '$argon2id$x', 'clinician', 'C') RETURNING id"
        ).fetchone()[0]
        seed_catalog(su, clinician, load_catalog(), deploy_profile="dev")
        assert PgTemplateStore(su).current("identity.locked")
        remove_seed_profile(settings, db)  # = the production profile
        with pytest.raises(TemplateError, match="template.not_current"):
            PgTemplateStore(su).current("identity.locked")
        with pytest.raises(TemplateError, match="seed_profile_not_installed"):
            seed_catalog(su, clinician, load_catalog(), deploy_profile="dev")


def test_seeding_works_from_a_session_without_the_clinic_search_path(settings, test_db, factory):
    """The CHECK functions must not depend on the caller's search_path (operator sessions)."""
    import psycopg

    clinician = factory.user("clinician")
    with psycopg.connect(**settings.conn_kwargs("superuser", test_db), autocommit=True) as bare:
        assert "clinic" not in bare.execute("SHOW search_path").fetchone()[0]
        seed_catalog(bare, clinician.id, load_catalog(), deploy_profile="dev")
