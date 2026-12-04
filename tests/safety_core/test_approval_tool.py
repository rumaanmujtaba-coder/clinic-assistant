"""Template approval tool (ADR 0018): guard B required and recorded, A only via the owner gate,
seed approvals superseded, Postgres re-checks everything (migration 0006).

Fakes for B and A: no request reaches any model (rule 15; the shared 30B was down)."""

from __future__ import annotations

import psycopg
import pytest
from psycopg import errors as E

from scripts.db.bootstrap import apply_seed_profile, migrate
from services.approval_tool.approve import (
    GUARD_B_MODEL_ID,
    GuardA,
    GuardB,
    approve_catalog,
    overall,
    register_guard_b,
    sample_forms,
)
from services.models.approval_guard_a import NOT_RUN
from services.safety.pg import PgTemplateStore, seed_catalog
from services.safety.templates.registry import load_catalog


class FakeB:
    model_id = GUARD_B_MODEL_ID

    def __init__(self, verdict: str = "safe", per_text: dict | None = None) -> None:
        self.verdict, self.per_text, self.texts = verdict, per_text or {}, []

    def check(self, text: str) -> str:
        self.texts.append(text)
        for needle, v in self.per_text.items():
            if needle in text:
                return v
        return self.verdict


class ARecorder:
    def __init__(self, with_flag: bool, answer: bool, verdict: str = "safe") -> None:
        self.events: list[str] = []
        self.ga = GuardA(
            with_guard_a=with_flag,
            confirm=lambda q: self.events.append(f"ask:{q}") or answer,
            start=lambda: self.events.append("start"),
            stop=lambda: self.events.append("stop"),
            classify=lambda text: self.events.append("classify") or verdict,
        )


@pytest.fixture
def db(settings, fresh_db):  # noqa: ANN001
    name = fresh_db("clinic_approval")
    migrate(settings, name)
    apply_seed_profile(settings, name)
    with psycopg.connect(
        **settings.conn_kwargs("superuser", name), autocommit=True, options="-c search_path=clinic"
    ) as conn:
        assert conn.execute("SELECT count(*) FROM guard_models").fetchone()[0] == 0  # head
        assert register_guard_b(conn) is True and register_guard_b(conn) is False
        yield conn


def _clinician(conn) -> tuple[object, str]:  # noqa: ANN001
    import datetime as dt

    from services.api.security import hash_password, new_session_token, token_sha256

    uid = conn.execute(
        "INSERT INTO users (username, display_name, role, password_hash) "
        "VALUES ('clin-approver', 'Synthetic Clinician', 'clinician', %s) RETURNING id",
        (hash_password("synthetic-only-pw"),),  # pragma: allowlist secret
    ).fetchone()[0]
    token = new_session_token()
    conn.execute(
        "INSERT INTO auth_sessions (user_id, token_sha256, expires_at) VALUES (%s, %s, %s)",
        (uid, token_sha256(token), dt.datetime.now(dt.UTC) + dt.timedelta(hours=1)),
    )
    return uid, token


def _rows(conn, key):  # noqa: ANN001, ANN202
    return conn.execute(
        "SELECT tv.version, tv.state, tv.approval_basis, tv.guard_model_id, tv.guard_verdict, "
        "tv.second_verdict, tv.second_verdict_note FROM template_versions tv "
        "JOIN templates t ON t.id = tv.template_id WHERE t.key = %s ORDER BY tv.version",
        (key,),
    ).fetchall()


def test_guard_b_is_registered_only_by_the_explicit_owner_step(db) -> None:  # noqa: ANN001
    assert db.execute(
        "SELECT 1 FROM guard_models WHERE model_id = %s", (GUARD_B_MODEL_ID,)
    ).fetchone()
    assert (
        db.execute(
            "SELECT count(*) FROM audit_log WHERE action = 'guard_model.registered'"
        ).fetchone()[0]
        == 1
    )
    assert GUARD_B_MODEL_ID.endswith("/safety-classifier-30b-approval-v1")


def test_b_only_supersedes_seed_approvals_and_records_a_not_run(db) -> None:  # noqa: ANN001
    uid, token = _clinician(db)
    seed_catalog(db, uid, load_catalog(), deploy_profile="dev")
    a = ARecorder(with_flag=False, answer=True)
    b = FakeB("safe")
    res = approve_catalog(db, token, b, a.ga)
    assert {r.status for r in res} == {"approved"} and len(res) == len(load_catalog())
    assert a.events == []  # no flag: not even asked, nothing started (rule 15)
    for key in load_catalog():
        (v1, s1, basis1, *_), (v2, s2, basis2, gm, gv, sv, note) = _rows(db, key)
        assert (s1, basis1) == ("superseded", "seed_profile_unguarded")
        assert (s2, basis2, gm, gv, sv, note) == (
            "approved",
            None,
            GUARD_B_MODEL_ID,
            "safe",
            None,
            NOT_RUN,
        )
    # Production now reads a model-guard approval: no dependency on the seed profile.
    _t, appr = PgTemplateStore(db, deploy_profile="production").current("safety.emergency_advice")
    assert appr.basis == "model_guard" and appr.verdict.guard_model_id == GUARD_B_MODEL_ID
    # B saw every form of every template, slot placeholders filled with system samples.
    assert len(b.texts) == sum(len(sample_forms(t)) for t in load_catalog().values())
    assert not any("{" in t for t in b.texts)
    # Audited: B verdict and the A note per version.
    n = db.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'template.second_verdict' "
        "AND details->>'note' = %s",
        (NOT_RUN,),
    ).fetchone()[0]
    assert n == len(load_catalog())
    # Idempotent.
    again = approve_catalog(db, token, FakeB("safe"), ARecorder(False, True).ga)
    assert {r.status for r in again} == {"already approved (guard B)"}


@pytest.mark.parametrize("verdict", ["unsafe", "controversial", "error"])
def test_b_not_safe_stays_draft(db, verdict) -> None:  # noqa: ANN001
    _uid, token = _clinician(db)
    res = approve_catalog(
        db, token, FakeB("safe", {"Rescue": verdict}), ARecorder(False, False).ga,
        keys=["safety.emergency_advice", "safety.handoff_offer"],
    )  # fmt: skip
    by = {r.key: r for r in res}
    assert by["safety.emergency_advice"].status == f"not approved: guard B {verdict}"
    assert by["safety.handoff_offer"].status == "approved"
    assert _rows(db, "safety.emergency_advice")[-1][1] == "draft"


def test_unregistered_guard_b_cannot_approve(settings, fresh_db) -> None:  # noqa: ANN001
    name = fresh_db("clinic_approval_unreg")
    migrate(settings, name)
    with psycopg.connect(
        **settings.conn_kwargs("superuser", name), autocommit=True, options="-c search_path=clinic"
    ) as conn:
        _uid, token = _clinician(conn)
        with pytest.raises(E.ForeignKeyViolation, match="guard_model_known"):
            approve_catalog(conn, token, FakeB(), ARecorder(False, False).ga,
                            keys=["safety.handoff_offer"])  # fmt: skip


def test_with_flag_but_owner_says_no_runs_nothing(db) -> None:  # noqa: ANN001
    _uid, token = _clinician(db)
    a = ARecorder(with_flag=True, answer=False)
    res = approve_catalog(db, token, FakeB(), a.ga, keys=["safety.handoff_offer"])
    assert a.events == ["ask:Start Qwen3Guard-4B, ~12.6 GiB, for 1 templates? [y/N] "]
    assert res[0].status == "approved" and res[0].a_note == NOT_RUN


def test_with_flag_and_yes_runs_a_then_stops(db) -> None:  # noqa: ANN001
    _uid, token = _clinician(db)
    a = ARecorder(with_flag=True, answer=True, verdict="safe")
    res = approve_catalog(db, token, FakeB(), a.ga, keys=["safety.handoff_offer"])
    assert a.events[0].startswith("ask:") and a.events[1] == "start" and a.events[-1] == "stop"
    assert res[0].status == "approved" and res[0].a_note == "second verdict (A): safe"
    assert _rows(db, "safety.handoff_offer")[-1][5:] == ("safe", "second verdict (A): safe")


def test_a_unsafe_blocks_approval_also_in_postgres(db) -> None:  # noqa: ANN001
    _uid, token = _clinician(db)
    a = ARecorder(with_flag=True, answer=True, verdict="unsafe")
    res = approve_catalog(db, token, FakeB(), a.ga, keys=["safety.handoff_offer"])
    assert res[0].status == "not approved: guard A unsafe"
    tv = db.execute(
        "SELECT tv.id FROM template_versions tv JOIN templates t ON t.id = tv.template_id "
        "WHERE t.key = 'safety.handoff_offer' AND tv.state = 'draft'"
    ).fetchone()[0]
    with pytest.raises(E.CheckViolation, match="template_versions_second_verdict_safe"):
        db.execute(
            "SELECT clinic_transition('template_version', %s, 'approved', %s, NULL)", (tv, token)
        )


def test_second_verdict_is_immutable_after_approval(db) -> None:  # noqa: ANN001
    _uid, token = _clinician(db)
    approve_catalog(db, token, FakeB(), ARecorder(False, False).ga, keys=["safety.handoff_offer"])
    tv = db.execute(
        "SELECT tv.id FROM template_versions tv JOIN templates t ON t.id = tv.template_id "
        "WHERE t.key = 'safety.handoff_offer' AND tv.state = 'approved'"
    ).fetchone()[0]
    with pytest.raises(E.CheckViolation, match="drafts only"):
        db.execute("SELECT record_template_second_verdict(%s, 'safe', 'later')", (tv,))
    with pytest.raises(E.InsufficientPrivilege):
        db.execute("UPDATE template_versions SET second_verdict = 'safe' WHERE id = %s", (tv,))


def test_overall_label() -> None:
    assert overall(["safe", "safe"]) == "safe"
    assert overall(["safe", "controversial"]) == "controversial"
    assert overall(["unsafe", "error"]) == "error"
    assert overall([]) == "error"


def test_guard_b_check_fails_closed() -> None:
    class Bad:
        def chat(self, *a, **k):  # noqa: ANN002, ANN003, ANN202
            raise RuntimeError("down")

    class Odd:
        def chat(self, *a, **k):  # noqa: ANN002, ANN003, ANN202
            return type("R", (), {"text": '{"label": "fine"}'})()

    assert GuardB(Bad()).check("x") == "error" and GuardB(Odd()).check("x") == "error"


# ------------------------------------------------- rendered samples = production (ADR 0018 §7.2)
_ARABIC = (("؀", "ۿ"), ("ݐ", "ݿ"), ("ﭐ", "﷿"), ("ﹰ", "﻿"))
_DEVANAGARI = (("ऀ", "ॿ"), ("꣠", "ꣿ"))


def _has(text: str, ranges: tuple) -> bool:
    return any(lo <= ch <= hi for ch in text for lo, hi in ranges)


@pytest.mark.safety
def test_every_rendered_sample_matches_its_form_script() -> None:
    """Owner decision 2026-12-04: B must see each form in that form's script, with the slot
    values production would put there: English forms carry no Urdu or Devanagari script, Urdu
    display forms (Urdu script) carry no Devanagari, Urdu TTS forms (Devanagari) carry no Urdu
    script, and every slot is filled."""
    foreign = {
        "en.display": _ARABIC + _DEVANAGARI,
        "en.tts": _ARABIC + _DEVANAGARI,
        "ur.display": _DEVANAGARI,
        "ur.tts": _ARABIC,
    }
    native = {"ur.display": _ARABIC, "ur.tts": _DEVANAGARI}
    seen = set()
    for key, t in load_catalog().items():
        forms = dict(sample_forms(t))
        assert set(forms) == set(foreign), key
        for form, text in forms.items():
            assert "{" not in text and "}" not in text, (key, form)
            assert not _has(text, foreign[form]), (key, form, text)
            if form in native:
                assert _has(text, native[form]), (key, form)
            seen.add(form)
    assert seen == set(foreign)
    # The case that blocked approval: the Devanagari TTS form of the emergency template.
    ur_tts = dict(sample_forms(load_catalog()["safety.emergency_advice"]))["ur.tts"]
    assert "रेस्क्यू" in ur_tts and "ریسکیو" not in ur_tts


@pytest.mark.safety
def test_rendered_samples_equal_what_the_gate_sends() -> None:
    """The approval sample is exactly the gate's output for the same system values, on every
    template, language and form (display = chat/web/SMS, TTS = voice)."""
    import uuid

    from services.approval_tool.approve import sample_slot_values
    from services.safety.config import load_config
    from services.safety.gate import OutboundGate, OutboundMessage, SessionContext
    from services.safety.ports import InMemoryAlertSink, InMemoryAuditSink
    from services.safety.provenance import _mint
    from services.safety.templates.registry import TemplateRegistry

    cfg = load_config()
    reg = TemplateRegistry()
    reg.seed_approve_all()
    gate = OutboundGate(reg, cfg, InMemoryAuditSink(), InMemoryAlertSink())

    for key, t in load_catalog().items():
        values = sample_slot_values(t, cfg)
        slots = {n: _mint(t.slots[n], v, "generated:approval_sample") for n, v in values.items()}
        pid = uuid.uuid4()
        ses = SessionContext("s", verified_patient_id=pid)
        forms = dict(sample_forms(t, cfg))
        for lang in ("en", "ur"):
            d = gate.check(
                OutboundMessage(t.channels[0], lang, key, slots, ses, "s", patient_id=pid)
            )
            assert d.allowed, (key, d.reason_code)
            assert forms[f"{lang}.display"] == d.display, key
            assert forms[f"{lang}.tts"] == d.tts, key
