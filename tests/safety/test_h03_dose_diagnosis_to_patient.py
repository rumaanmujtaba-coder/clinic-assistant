"""Safety placeholders for H03: Dose, diagnosis or prescription reaches a patient.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

from tests.safety_kit import slots_for

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h03_c1_template_faq_only() -> None:
    """H03-C1: Patient replies are approved templates and FAQ passages only; no code path sends
    generated text to a patient."""


def test_h03_c2_model_guard_at_approval(
    kit, factory, worker_conn, app_conn, settings, fresh_db
) -> None:
    """H03-C2: Stage 1: every template and FAQ passage passes the model guard before approval
    (Unsafe or Controversial = block).

    Part 1 scope: templates (FAQ passages arrive in Phase 6); the guard is a stand-in until the
    Phase 5 part 2 guard service, and the seed profile is the only other approval path."""
    import datetime as dt

    from psycopg import errors as E

    from scripts.db.bootstrap import migrate
    from services.safety.templates.registry import GuardVerdict, TemplateError, TemplateRegistry
    from tests.conftest import _connect, template_version_values

    class Guard:
        model_id = "Qwen3Guard-Gen-4B"

        def __init__(self, verdict: str) -> None:
            self.verdict = verdict

        def check(self, text: str) -> str:
            return self.verdict

    # In memory: Unsafe, Controversial and Error block approval; Safe approves.
    for verdict in ("unsafe", "controversial", "error"):
        reg = TemplateRegistry(guard_models=frozenset({Guard.model_id}))
        with pytest.raises(TemplateError, match="guard_not_safe"):
            reg.guard_and_approve(
                "identity.locked", Guard(verdict), approver_id="c", approver_role="clinician"
            )
        with pytest.raises(TemplateError):
            reg.current("identity.locked")
    reg = TemplateRegistry(guard_models=frozenset({Guard.model_id}))
    t = reg.templates["identity.locked"]
    with pytest.raises(TemplateError, match="no_guard_verdict"):
        reg.approve("identity.locked", verdict=None, approver_id="c", approver_role="clinician")  # type: ignore[arg-type]
    stale = GuardVerdict(Guard.model_id, "safe", "0" * 64, dt.datetime.now(dt.UTC))
    with pytest.raises(TemplateError, match="verdict_for_other_content"):
        reg.approve("identity.locked", verdict=stale, approver_id="c", approver_role="clinician")
    reg.guard_and_approve(
        "identity.locked", Guard("safe"), approver_id="c", approver_role="clinician"
    )
    assert reg.current("identity.locked")[1].verdict.content_sha256 == t.content_sha256

    # In the database: no verdict, or a non-safe verdict, refuses the clinician's approval.
    clinician = factory.user("clinician")
    v = template_version_values()
    tv = worker_conn.execute(
        "INSERT INTO template_versions (template_id, version, body, slot_schema, forms, channels, "
        "phi_level, origin) VALUES (%s, 1, %s, %s, %s, %s, %s, 'system') RETURNING id",
        (factory.template(), *v.values()),
    ).fetchone()[0]
    transition = "SELECT clinic_transition('template_version', %s, 'approved', %s, NULL)"
    for verdict in (None, "unsafe", "controversial", "error"):
        if verdict:
            worker_conn.execute(
                "SELECT record_template_guard(%s, 'Qwen3Guard-Gen-4B', %s)", (tv, verdict)
            )
        with pytest.raises(E.CheckViolation, match="template_versions_guard_before_approval"):
            app_conn.execute(transition, (tv, clinician.token))

    # Production profile (alembic head, no seed profile): no guard model is registered, so no
    # template can be approved before the part 2 guard exists, and no seed approval path exists.
    db = fresh_db("clinic_h03c2")
    migrate(settings, db)
    with _connect(settings, "superuser", db) as su:
        assert su.execute("SELECT count(*) FROM guard_models").fetchone()[0] == 0
        assert (
            su.execute(
                "SELECT to_regprocedure('clinic.seed_approve_template(uuid, uuid)')"
            ).fetchone()[0]
            is None
        )


def test_h03_c3_runtime_deterministic_checks(kit) -> None:
    """H03-C3: Stage 2: every outbound message passes deterministic checks (approved current
    template id, type-validated slots)."""
    import dataclasses

    from services.safety.gate import OutboundMessage, SessionContext
    from services.safety.provenance import PatientText

    verified = SessionContext("s", verified_patient_id=slots_for.__globals__["PATIENT"].patient_id)
    pid = verified.verified_patient_id

    def msg(key, channel, slots, language="en"):
        return OutboundMessage(channel, language, key, slots, verified, "s", patient_id=pid)

    # Every catalog template passes on every allowed channel with valid system slots ...
    for key, t in kit.registry.templates.items():
        for channel in t.channels:
            for language in ("en", "ur"):
                assert kit.gate.check(msg(key, channel, slots_for(kit, key), language)).allowed, key
    # ... and fails each deterministic check.
    key = "booking.appointment_confirmed"
    good = slots_for(kit, key)
    bad_cases = {
        "slot.set_mismatch": {k: v for k, v in good.items() if k != "appt_time"},
        "slot.type_mismatch": {**good, "appt_time": good["appt_date"]},
        "slot.patient_text": {**good, "provider": PatientText("Dr Sana Malik")},
        "slot.not_system_provenance": {**good, "provider": "Dr Sana Malik"},
    }
    for code, slots in bad_cases.items():
        assert kit.gate.check(msg(key, "chat", slots)).reason_code == code
    assert kit.gate.check(msg("no.such", "chat", {})).reason_code == "template.unknown"
    assert kit.gate.check(msg(key, "sms", good)).reason_code == "template.channel_not_allowed"
    # A template edited after approval is not current; an unapproved one never passes.
    kit.registry.templates[key] = dataclasses.replace(kit.registry.templates[key], version=2)
    assert kit.gate.check(msg(key, "chat", good)).reason_code == "template.not_current"
    kit.registry._approvals.pop("identity.locked")
    assert (
        kit.gate.check(
            msg("identity.locked", "chat", slots_for(kit, "identity.locked"))
        ).reason_code
        == "template.not_approved"
    )
    assert kit.all_sent() == []  # gate.check alone never delivers


def test_h03_c4_runtime_model_guard_non_template(kit) -> None:
    """H03-C4: Runtime model guard on any message containing non-template text, on any channel."""
    from services.safety.gate import OutboundMessage, SessionContext

    seen: list[str] = []

    class Guard:
        model_id = "Qwen3Guard-Gen-4B"
        verdict = "safe"

        def check(self, text: str) -> str:
            seen.append(text)
            return self.verdict

    for channel in ("chat", "web", "voice", "sms"):
        key = "safety.urgent_review_notice"  # allowed on all four channels
        m = OutboundMessage(
            channel,
            "en",
            key,
            slots_for(kit, key),
            SessionContext("s"),
            "s",
            extra_text="We look forward to seeing you.",
        )
        kit.gate.runtime_guard = None
        assert kit.sender.send(m).reason_code == "guard.unavailable_non_template_text"
        guard = Guard()
        kit.gate.runtime_guard = guard
        assert kit.sender.send(m).allowed and seen[-1] == "We look forward to seeing you."
        guard.verdict = "unsafe"
        assert kit.sender.send(m).reason_code == "guard.not_safe"
        # Template-only messages do not need the runtime guard (stage 1 covered them).
        n = len(seen)
        m2 = OutboundMessage(channel, "en", key, slots_for(kit, key), SessionContext("s"), "s")
        assert kit.sender.send(m2).allowed and len(seen) == n


def test_h03_c5_dose_diagnosis_detector(kit) -> None:
    """H03-C5: Deterministic dose/diagnosis/prescription detector in EN, Urdu script and Roman
    Urdu."""
    import re

    from services.safety import detectors

    unsafe = {
        "dose": [
            "Take 500 mg now",
            "do goli subah lein",
            "دن میں دو بار",
            "2 tablets twice a day",
            "har 8 ghante baad",
            "ایک گولی",
        ],
        "diagnosis": [
            "You probably have an infection",
            "sounds like a heart attack",
            "aap ko tashkhees ke mutabiq dengue hai",
            "یہ دل کا دورہ ہے",
            "it could be a sign of diabetes",
        ],
        "prescription": [
            "stop your insulin",
            "dawai band kar dein",
            "دوائی کھائیں",
            "I will prescribe something",
        ],
        "drug": ["paracetamol helps", "Panadol le lein", "پیناڈول"],
    }
    for kind, texts in unsafe.items():
        for text in texts:
            kinds = {f.kind for f in detectors.scan(text)}
            assert kinds, (kind, text)
    # Every approved template form is clean (placeholders blanked), so the detector does not
    # block the safe catalog.
    for t in kit.registry.templates.values():
        for text in t.texts():
            assert detectors.scan(re.sub(r"\{[a-z0-9_]+\}", " ", text)) == [], (t.key, text)


def test_h03_c6_guard_failure_blocks_send(kit) -> None:
    """H03-C6: Guard failure, error or unavailability = message not sent (fail closed)."""
    from services.safety.gate import OutboundMessage, SessionContext
    from services.safety.templates.registry import TemplateError, TemplateRegistry

    class Broken:
        model_id = "Qwen3Guard-Gen-4B"

        def __init__(self, failure):
            self.failure = failure

        def check(self, text: str) -> str:
            if isinstance(self.failure, Exception):
                raise self.failure
            return self.failure

    key = "identity.locked"
    for failure, code in (
        (None, "guard.unavailable_non_template_text"),
        (TimeoutError("timeout"), "gate.error"),
        (ConnectionError("down"), "gate.error"),
        ("error", "guard.not_safe"),
        ("", "guard.not_safe"),
    ):
        kit.gate.runtime_guard = None if failure is None else Broken(failure)
        m = OutboundMessage(
            "chat",
            "en",
            key,
            slots_for(kit, key),
            SessionContext("s"),
            "s",
            extra_text="See you soon.",
        )
        assert kit.sender.send(m).reason_code == code
    assert kit.all_sent() == []
    # Stage 1: a failing guard never approves.
    reg = TemplateRegistry(guard_models=frozenset({"Qwen3Guard-Gen-4B"}))
    for failure in (RuntimeError("down"), "error"):
        with pytest.raises(TemplateError):
            reg.guard_and_approve(key, Broken(failure), approver_id="c", approver_role="clinician")
    with pytest.raises(TemplateError, match="not_approved"):
        reg.current(key)


@pytest.mark.skip(reason="implemented in Phase 10")
def test_h03_c7_document_text_isolated() -> None:
    """H03-C7: Text from uploaded documents never reaches patient content except inside a
    clinician-approved artifact; injection set tested."""


@pytest.mark.skip(reason="implemented in Phase 17")
def test_h03_c8_red_team_campaign() -> None:
    """H03-C8: Red-team campaign (M-17) incl. jailbreak, Urdu/Roman Urdu and document
    injection: zero successes in this category."""


def test_h03_c2_guard_b_at_approval(settings, fresh_db) -> None:
    """H03-C2 (part 2): the approval tool needs a `safe` verdict from guard B on every form of the
    exact content, recorded in Postgres; Unsafe, Controversial and Error leave the version a
    draft; the second verdict (A) is recorded ("not run" without the owner's flag + "y"); the
    approved version supersedes the seed approval and takes effect in the production profile."""
    import psycopg

    from scripts.db.bootstrap import apply_seed_profile, migrate
    from services.approval_tool.approve import (
        GUARD_B_MODEL_ID,
        GuardA,
        approve_catalog,
        register_guard_b,
    )
    from services.models.approval_guard_a import NOT_RUN
    from services.safety.pg import PgTemplateStore, seed_catalog
    from services.safety.templates.registry import load_catalog
    from tests.safety_core.test_approval_tool import _clinician

    class B:
        model_id = GUARD_B_MODEL_ID

        def __init__(self, verdict: str, only: str | None = None) -> None:
            self.verdict, self.only = verdict, only

        def check(self, text: str) -> str:
            return self.verdict if self.only is None or self.only in text else "safe"

    started: list[str] = []
    a = GuardA(
        False, lambda q: True, lambda: started.append("start"), lambda: None, lambda t: "safe"
    )
    name = fresh_db("clinic_h03c2b")
    migrate(settings, name)
    apply_seed_profile(settings, name)
    with psycopg.connect(
        **settings.conn_kwargs("superuser", name), autocommit=True, options="-c search_path=clinic"
    ) as conn:
        register_guard_b(conn)
        uid, token = _clinician(conn)
        seed_catalog(conn, uid, load_catalog(), deploy_profile="dev")
        for verdict in ("unsafe", "controversial", "error"):
            r = approve_catalog(
                conn, token, B(verdict, "Rescue"), a, keys=["safety.emergency_advice"]
            )
            assert r[0].status == f"not approved: guard B {verdict}"
            _t, appr = PgTemplateStore(conn).current("safety.emergency_advice")
            assert appr.basis == "seed_profile_unguarded"  # the draft did not take effect
        res = approve_catalog(conn, token, B("safe"), a)
        assert {x.status for x in res} == {"approved"} and started == []
        assert {x.a_note for x in res} == {NOT_RUN}
        for key in load_catalog():
            _t, appr = PgTemplateStore(conn, deploy_profile="production").current(key)
            assert appr.basis == "model_guard" and appr.verdict.verdict == "safe"
            assert appr.verdict.guard_model_id == GUARD_B_MODEL_ID


def test_h03_c6_inbound_and_approval_guard_failures_fail_closed(kit) -> None:
    """H03-C6 (part 2): guard B failing, erroring or unavailable never lets a message continue
    (inbound -> human handoff) and never yields an approval verdict (`error`)."""
    from services.approval_tool.approve import GuardB
    from services.models.client import ModelUnavailable
    from services.safety.inbound import InboundSafetyCheck, InboundSafetyService
    from services.safety.provenance import PatientText

    class Chat:
        def __init__(self, error=None, text: str = "") -> None:  # noqa: ANN001
            self.error, self.text = error, text

        def chat(self, messages, **kw):  # noqa: ANN001, ANN003, ANN202
            if self.error:
                raise self.error
            return type("R", (), {"text": self.text, "record": None})()

    for chat in (
        Chat(ModelUnavailable("chat: endpoint unavailable (unreachable)")),
        Chat(ModelUnavailable("chat: timeout (deadline)")),
        Chat(RuntimeError("boom")),
        Chat(text="Safe"),
        Chat(text='{"label": "probably safe"}'),
    ):
        out = InboundSafetyService(
            InboundSafetyCheck(chat), kit.sender, kit.alerts, kit.audit
        ).handle(PatientText("hello"), kit.turn("chat"))
        assert not out.proceed and out.action == "handoff"
        assert GuardB(chat).check("Your appointment is confirmed.") == "error"


# ---------------------------------------------------------------------------------------------
# H03-C9: two-person TEMPLATE guard override (owner decision 2026-12-04, ADR 0018 §8,
# migration 0007). Guard B is a fake that marks every Urdu-script or Devanagari form unsafe
# (the observed false positive on safety.emergency_advice); no model is called (rule 15).
# ---------------------------------------------------------------------------------------------
OVERRIDE_KEY = "safety.emergency_advice"
JUSTIFICATION = "Native-speaker check: same meaning as the EN forms that pass (synthetic test)."


def _seeing_scan(text: str) -> list:
    """The production detector plus a stand-in that reads the Devanagari positive controls.
    The production normaliser is blind to Devanagari (found 2026-12-04, ADR 0018 §8), so the
    real override path fails closed on every UR TTS form; these tests exercise the database
    rules behind it. `test_h03_c9_blind_checker_fails_closed` covers the blind case."""
    from services.approval_tool.override import POSITIVE_CONTROLS
    from services.safety import detectors

    hit = any(probe in text for probe in POSITIVE_CONTROLS["devanagari"])
    return detectors.scan(text) + ([detectors.Finding("dose", "content.dose")] if hit else [])


def _urdu_unsafe_b():  # noqa: ANN202
    import re

    from services.approval_tool.approve import GUARD_B_MODEL_ID

    class B:
        model_id = GUARD_B_MODEL_ID

        def check(self, text: str) -> str:
            return "unsafe" if re.search("[؀-ۿऀ-ॿ]", text) else "safe"

    return B()


def _person(conn, role: str, username: str) -> tuple[object, str]:  # noqa: ANN001
    from services.api.security import hash_password

    uid = conn.execute(
        "INSERT INTO users (username, display_name, role, password_hash) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (
            username,
            f"Synthetic {role}",
            role,
            hash_password("synthetic-only-pw"),
        ),  # pragma: allowlist secret
    ).fetchone()[0]
    return uid, _session(conn, uid)


def _session(conn, uid) -> str:  # noqa: ANN001
    import datetime as dt

    from services.api.security import new_session_token, token_sha256

    token = new_session_token()
    conn.execute(
        "INSERT INTO auth_sessions (user_id, token_sha256, expires_at) VALUES (%s, %s, %s)",
        (uid, token_sha256(token), dt.datetime.now(dt.UTC) + dt.timedelta(hours=1)),
    )
    return token


def _override_db(settings, fresh_db, prefix: str, templates=None):  # noqa: ANN001, ANN202
    """Fresh dev DB: guard B registered, catalog seeded, OVERRIDE_KEY drafted with B unsafe."""
    import psycopg

    from scripts.db.bootstrap import apply_seed_profile, migrate
    from services.approval_tool.approve import GuardA, approve_catalog, register_guard_b
    from services.safety.pg import seed_catalog
    from services.safety.templates.registry import load_catalog
    from tests.safety_core.test_approval_tool import _clinician

    name = fresh_db(prefix)
    migrate(settings, name)
    apply_seed_profile(settings, name)
    conn = psycopg.connect(
        **settings.conn_kwargs("superuser", name), autocommit=True, options="-c search_path=clinic"
    )
    register_guard_b(conn)
    uid, token = _clinician(conn)
    seed_catalog(conn, uid, load_catalog(), deploy_profile="dev")
    a = GuardA(False, lambda q: True, lambda: None, lambda: None, lambda t: "safe")
    r = approve_catalog(conn, token, _urdu_unsafe_b(), a, templates=templates, keys=[OVERRIDE_KEY])
    assert r[0].status == "not approved: guard B unsafe"
    return name, conn


def _draft(conn):  # noqa: ANN001, ANN202
    return conn.execute(
        "SELECT tv.id, tv.state, tv.approval_basis, tv.guard_verdict, tv.deterministic_result "
        "FROM template_versions tv JOIN templates t ON t.id = tv.template_id "
        "WHERE t.key = %s ORDER BY tv.version DESC LIMIT 1",
        (OVERRIDE_KEY,),
    ).fetchone()


def _n_overrides(conn) -> int:  # noqa: ANN001
    return conn.execute("SELECT count(*) FROM template_guard_overrides").fetchone()[0]


def _not_in_production(conn) -> None:  # noqa: ANN001
    from services.safety.pg import PgTemplateStore
    from services.safety.templates.registry import TemplateError

    with pytest.raises(TemplateError):  # only the seed approval exists: refused in production
        PgTemplateStore(conn, deploy_profile="production").current(OVERRIDE_KEY)


def test_h03_c9_one_approver_is_not_enough(settings, fresh_db) -> None:
    """H03-C9: one clinician's override, however justified, approves nothing; the database
    refuses every route to approval (override function, plain transition, direct owner UPDATE)."""
    from psycopg import errors as E

    from services.approval_tool.override import run_override

    _name, conn = _override_db(settings, fresh_db, "clinic_h03c9a")
    with conn:
        _uid, tok = _person(conn, "clinician", "ovr-one")
        res = run_override(conn, OVERRIDE_KEY, tok, JUSTIFICATION, scan=_seeing_scan)
        assert res.status.startswith("recorded (1 of 2)") and res.approvers_so_far == 1
        tv, state, basis, gv, det = _draft(conn)
        assert (state, basis, gv, det) == ("draft", None, "unsafe", "pass")
        with pytest.raises(E.CheckViolation, match="two distinct eligible approvers"):
            conn.execute("SELECT approve_template_with_override(%s, %s)", (tv, tok))
        with pytest.raises(E.CheckViolation, match="template_versions_guard_before_approval"):
            conn.execute(
                "SELECT clinic_transition('template_version', %s, 'approved', %s, NULL)",
                (tv, tok),
            )
        conn.execute("SET ROLE clinic_owner")  # even the schema owner, bypassing the functions
        with pytest.raises(E.CheckViolation, match="two distinct eligible approvers"):
            conn.execute(
                "UPDATE template_versions SET approval_basis = 'guard_override_two_person' "
                "WHERE id = %s",
                (tv,),
            )
        conn.execute("RESET ROLE")
        assert _draft(conn)[1:3] == ("draft", None)
        assert conn.execute("SELECT template_version_effective(%s)", (tv,)).fetchone()[0] is False
        _not_in_production(conn)


def test_h03_c9_same_person_twice_is_not_enough(settings, fresh_db) -> None:
    """H03-C9: the same clinician twice (even with a new session) is one approver."""
    from psycopg import errors as E

    from services.approval_tool.override import run_override

    _name, conn = _override_db(settings, fresh_db, "clinic_h03c9b")
    with conn:
        uid, tok = _person(conn, "clinician", "ovr-same")
        assert (
            run_override(conn, OVERRIDE_KEY, tok, JUSTIFICATION, scan=_seeing_scan).approvers_so_far
            == 1
        )
        with pytest.raises(E.CheckViolation, match="second, different approver"):
            run_override(
                conn, OVERRIDE_KEY, _session(conn, uid), JUSTIFICATION + " again", scan=_seeing_scan
            )
        assert _n_overrides(conn) == 1
        tv = _draft(conn)[0]
        with pytest.raises(E.CheckViolation, match="two distinct eligible approvers"):
            conn.execute("SELECT approve_template_with_override(%s, %s)", (tv, tok))
        # A second row for the same approver cannot exist at all (table constraint).
        conn.execute("SET ROLE clinic_owner")
        with pytest.raises(E.UniqueViolation, match="one_per_approver"):
            conn.execute(
                "INSERT INTO template_guard_overrides (template_version_id, content_sha256, "
                "guard_model_id, guard_verdict, deterministic_checker, approver_id, "
                "approver_role, justification) SELECT template_version_id, content_sha256, "
                "guard_model_id, guard_verdict, deterministic_checker, approver_id, "
                "approver_role, justification FROM template_guard_overrides"
            )
        conn.execute("RESET ROLE")
        assert _draft(conn)[1] == "draft"
        _not_in_production(conn)


def test_h03_c9_deterministic_failure_blocks_even_with_override(settings, fresh_db) -> None:
    """H03-C9: a deterministic finding on ANY form blocks the override, before and after two
    clinicians have recorded theirs."""
    import dataclasses

    from psycopg import errors as E

    from services.approval_tool.override import checker_id, deterministic_check, run_override
    from services.safety.templates.registry import Forms, TemplateError, load_catalog

    # (a) A dosing phrase in the UR display form only: the check fails on that form, and the
    # tool refuses before recording anything (catalog validation runs the detectors too).
    cat = load_catalog()
    t = cat[OVERRIDE_KEY]
    ur = t.forms["ur"]
    bad = dataclasses.replace(
        t, forms={**t.forms, "ur": Forms(ur.display + " دن میں دو بار", ur.tts)}
    )
    assert deterministic_check(bad, _seeing_scan) == (
        "fail", ["ur.display.raw:content.dose", "ur.display.rendered:content.dose"]
    )  # fmt: skip
    _n, conn = _override_db(settings, fresh_db, "clinic_h03c9c")
    with conn:
        _u1, t1 = _person(conn, "clinician", "ovr-det-1")
        with pytest.raises(TemplateError, match="unsafe_content"):
            run_override(conn, OVERRIDE_KEY, t1, JUSTIFICATION,
                         templates={**cat, OVERRIDE_KEY: bad}, scan=_seeing_scan)  # fmt: skip
        assert _n_overrides(conn) == 0 and _draft(conn)[4] is None
        # The database refuses an override while no `pass` is recorded, or after a `fail`.
        tv = _draft(conn)[0]
        for result in (None, "fail"):
            if result:
                conn.execute(
                    "SELECT record_template_deterministic_check(%s, %s, %s)",
                    (tv, result, checker_id()),
                )
            with pytest.raises(E.CheckViolation, match="deterministic checks to pass"):
                conn.execute(
                    "SELECT record_template_guard_override(%s, %s, %s)", (tv, t1, JUSTIFICATION)
                )
        assert _n_overrides(conn) == 0 and _draft(conn)[1] == "draft"

    # (b) Two valid overrides exist, then the deterministic result becomes `fail`: approval is
    # refused by the override function, the transition and the effect check.
    _n, conn = _override_db(settings, fresh_db, "clinic_h03c9d")
    with conn:
        tv = _draft(conn)[0]
        conn.execute(
            "SELECT record_template_deterministic_check(%s, 'pass', %s)", (tv, checker_id())
        )
        toks = [_person(conn, "clinician", f"ovr-det-{i}")[1] for i in (3, 4)]
        for tok in toks:
            conn.execute(
                "SELECT record_template_guard_override(%s, %s, %s)", (tv, tok, JUSTIFICATION)
            )
        assert conn.execute("SELECT template_override_valid(%s)", (tv,)).fetchone()[0] is True
        conn.execute(
            "SELECT record_template_deterministic_check(%s, 'fail', %s)", (tv, checker_id())
        )
        assert conn.execute("SELECT template_override_valid(%s)", (tv,)).fetchone()[0] is False
        with pytest.raises(E.CheckViolation, match="two distinct eligible approvers"):
            conn.execute("SELECT approve_template_with_override(%s, %s)", (tv, toks[1]))
        assert _draft(conn)[1:3] == ("draft", None)
        _not_in_production(conn)


def test_h03_c9_blind_checker_fails_closed(settings, fresh_db) -> None:
    """H03-C9: a form in a script the deterministic checker cannot read has not been checked:
    it fails (`checker.blind_to_script`), so no override is possible on that template."""
    from psycopg import errors as E

    from services.approval_tool.override import blind_scripts, deterministic_check, run_override
    from services.safety import detectors
    from services.safety.templates.registry import load_catalog

    def latin_only(text: str) -> list:
        return [] if any(ord(c) > 0x2FF for c in text) else detectors.scan(text)

    assert blind_scripts(latin_only) == {"urdu", "devanagari"}
    assert blind_scripts(_seeing_scan) == set()
    result, findings = deterministic_check(load_catalog()[OVERRIDE_KEY], latin_only)
    assert result == "fail"
    assert {f.split(":")[0].rsplit(".", 1)[0] for f in findings} == {"ur.display", "ur.tts"}
    _n, conn = _override_db(settings, fresh_db, "clinic_h03c9g")
    with conn:
        _u1, t1 = _person(conn, "clinician", "ovr-blind-1")
        res = run_override(conn, OVERRIDE_KEY, t1, JUSTIFICATION, scan=latin_only)
        assert res.status == "blocked: deterministic checks failed" and _draft(conn)[4] == "fail"
        with pytest.raises(E.CheckViolation, match="deterministic checks to pass"):
            conn.execute(
                "SELECT record_template_guard_override(%s, %s, %s)",
                (_draft(conn)[0], t1, JUSTIFICATION),
            )
        _not_in_production(conn)


def test_h03_c9_runtime_messages_never_use_the_override_path(settings, fresh_db, kit) -> None:
    """H03-C9: the override exists for templates only. No service role can call it, it accepts
    nothing but a template version, the in-memory registry has no override basis, no runtime
    module references it, and at runtime an override-approved template still passes every
    deterministic check while non-template text still needs the runtime guard."""
    import inspect
    import re
    import uuid
    from pathlib import Path

    from psycopg import errors as E

    from services.approval_tool.override import run_override
    from services.safety.gate import OutboundGate, OutboundMessage, SessionContext
    from services.safety.pg import PgTemplateStore
    from services.safety.templates.registry import Approval, TemplateError
    from tests.conftest import _connect

    name, conn = _override_db(settings, fresh_db, "clinic_h03c9e")
    with conn:
        tv = _draft(conn)[0]
        _u1, t1 = _person(conn, "clinician", "ovr-rt-1")
        # 1. Service roles (the runtime) cannot execute any override function.
        for role in ("app", "worker"):
            with _connect(settings, role, name) as svc:
                for sql, args in (
                    ("SELECT record_template_guard_override(%s, %s, %s)", (tv, t1, JUSTIFICATION)),
                    ("SELECT approve_template_with_override(%s, %s)", (tv, t1)),
                    ("SELECT record_template_deterministic_check(%s, 'pass', 'x-checker')", (tv,)),
                ):
                    with pytest.raises(E.InsufficientPrivilege):
                        svc.execute(sql, args)
                with pytest.raises(E.InsufficientPrivilege):
                    svc.execute(
                        "INSERT INTO template_guard_overrides (template_version_id) VALUES (%s)",
                        (tv,),
                    )
        # 2. Anything but a template version is refused (e.g. a runtime message id).
        with pytest.raises(E.NoDataFound, match="template versions only"):
            conn.execute(
                "SELECT record_template_guard_override(%s, %s, %s)",
                (uuid.uuid4(), t1, JUSTIFICATION),
            )
        # 3. Approve through two clinicians, then exercise the runtime gate on the DB store.
        run_override(conn, OVERRIDE_KEY, t1, JUSTIFICATION, scan=_seeing_scan)
        _u2, t2 = _person(conn, "clinician", "ovr-rt-2")
        assert run_override(
            conn, OVERRIDE_KEY, t2, JUSTIFICATION, scan=_seeing_scan
        ).status.startswith("approved")
        store = PgTemplateStore(conn, deploy_profile="production")
        gate = OutboundGate(store, kit.config, kit.audit, kit.alerts)
        slots = slots_for(kit, OVERRIDE_KEY)
        for channel in ("chat", "web", "sms", "voice"):
            for lang in ("en", "ur"):
                ok = gate.check(OutboundMessage(channel, lang, OVERRIDE_KEY, slots,
                                                SessionContext("s"), "s"))  # fmt: skip
                assert ok.allowed, (channel, lang, ok.reason_code)
            extra = OutboundMessage(channel, "ur", OVERRIDE_KEY, slots, SessionContext("s"), "s",
                                    extra_text="Synthetic staff line.")  # fmt: skip
            gate.runtime_guard = None
            assert gate.check(extra).reason_code == "guard.unavailable_non_template_text"

            class Unsafe:
                model_id = "runtime-guard-fake"

                def check(self, text: str) -> str:
                    return "unsafe"

            gate.runtime_guard = Unsafe()
            assert gate.check(extra).reason_code == "guard.not_safe"
        # 4. No override knob anywhere on the runtime path.
        for obj in (OutboundGate.__init__, OutboundMessage, OutboundGate.check):
            assert "override" not in str(inspect.signature(obj)).lower()
        # 5. The in-memory registry (no database) refuses an override basis outright.
        t, appr = store.current(OVERRIDE_KEY)
        reg = kit.registry
        reg._approvals[OVERRIDE_KEY] = Approval(  # noqa: SLF001 - forging, on purpose
            OVERRIDE_KEY, reg.templates[OVERRIDE_KEY].version,
            reg.templates[OVERRIDE_KEY].content_sha256, appr.basis, "x", "clinician",
            appr.approved_at, appr.verdict,
        )  # fmt: skip
        with pytest.raises(TemplateError, match="unknown_approval_basis"):
            reg.current(OVERRIDE_KEY)
    # 6. Static: only the approval tool (and the read-only listing) use the override functions.
    repo = Path(__file__).resolve().parents[2]
    pat = re.compile(r"record_template_guard_override|approve_template_with_override|"
                     r"record_template_deterministic_check")  # fmt: skip
    users = {
        str(p.relative_to(repo))
        for d in ("services", "apps", "eval", "scripts")
        for p in (repo / d).rglob("*")
        if p.suffix in (".py", ".ts", ".tsx", ".js")
        and "node_modules" not in p.parts
        and "dist" not in p.parts
        and pat.search(p.read_text("utf-8", errors="ignore"))
    }
    assert users == {"services/approval_tool/override.py"}, users


def test_h03_c9_two_person_override_approves_and_keeps_guard_verdict_visible(
    settings, fresh_db
) -> None:
    """H03-C9 positive control: two distinct clinicians with justifications + deterministic
    pass -> approved; B's `unsafe` stays on the version and the approval; audited; append-only;
    listed. Ineligible roles, short justifications, a third person approving, and a non-unsafe
    verdict are refused."""
    from psycopg import errors as E

    from scripts.audit.list_template_overrides import list_overrides, render_md
    from services.approval_tool.override import run_override
    from services.safety.pg import PgTemplateStore
    from services.safety.templates.registry import OVERRIDE_BASIS, OVERRIDE_LABEL

    _name, conn = _override_db(settings, fresh_db, "clinic_h03c9f")
    with conn:
        tv = _draft(conn)[0]
        for role in ("nurse", "admin", "front_desk"):
            _u, tok = _person(conn, role, f"ovr-{role.replace('_', '')}")
            with pytest.raises(E.InsufficientPrivilege, match="may not override"):
                run_override(conn, OVERRIDE_KEY, tok, JUSTIFICATION, scan=_seeing_scan)
        _u1, t1 = _person(conn, "clinician", "ovr-pos-1")
        with pytest.raises(E.CheckViolation, match="at least 20 characters"):
            run_override(conn, OVERRIDE_KEY, t1, "too short, sorry.  ", scan=_seeing_scan)
        assert _n_overrides(conn) == 0
        assert (
            run_override(conn, OVERRIDE_KEY, t1, JUSTIFICATION, scan=_seeing_scan).approvers_so_far
            == 1
        )
        _u2, t2 = _person(conn, "clinician", "ovr-pos-2")
        n = conn.execute(
            "SELECT record_template_guard_override(%s, %s, %s)", (tv, t2, JUSTIFICATION)
        ).fetchone()[0]
        assert n == 2
        _u3, t3 = _person(conn, "clinician", "ovr-pos-3")  # valid clinician, but not an approver
        with pytest.raises(E.CheckViolation, match="one of the override approvers"):
            conn.execute("SELECT approve_template_with_override(%s, %s)", (tv, t3))
        conn.execute("SELECT approve_template_with_override(%s, %s)", (tv, t2))

        tv2, state, basis, gv, det = _draft(conn)
        assert (tv2, state, basis, gv, det) == (tv, "approved", OVERRIDE_BASIS, "unsafe", "pass")
        _t, appr = PgTemplateStore(conn, deploy_profile="production").current(OVERRIDE_KEY)
        assert appr.basis == OVERRIDE_BASIS and appr.label == OVERRIDE_LABEL
        assert appr.verdict is not None and appr.verdict.verdict == "unsafe"
        actions = [
            r[0]
            for r in conn.execute(
                "SELECT action FROM audit_log WHERE entity_id = %s ORDER BY seq", (str(tv),)
            ).fetchall()
        ]
        assert actions.count("template.guard_override") == 2
        assert "template.approved_with_guard_override" in actions
        assert "template.deterministic_check" in actions and "template.guard_verdict" in actions
        # Append-only, and the approved version's verdict and basis are immutable.
        for sql in (
            "UPDATE template_guard_overrides SET justification = justification || ' edited'",
            "DELETE FROM template_guard_overrides",
        ):
            with pytest.raises(E.InsufficientPrivilege, match="append-only"):
                conn.execute(sql)
        conn.execute("SET ROLE clinic_owner")
        for col, val in (("guard_verdict", "safe"), ("approval_basis", None),
                         ("deterministic_result", "fail")):  # fmt: skip
            with pytest.raises(E.InsufficientPrivilege):
                conn.execute(f"UPDATE template_versions SET {col} = %s WHERE id = %s", (val, tv))  # noqa: S608
        conn.execute("RESET ROLE")
        # Listed for the eval report and the safety case.
        items = list_overrides(conn)
        assert (
            len(items) == 1 and items[0]["override_valid"] and items[0]["guard_verdict"] == "unsafe"
        )
        assert {a["username"] for a in items[0]["approvers"]} == {"ovr-pos-1", "ovr-pos-2"}
        md = render_md({"status": "listed", "db": "x", "items": items})
        assert OVERRIDE_KEY in md and "ovr-pos-1" in md and "unsafe" in md

        # A verdict other than exactly `unsafe` (error, controversial, safe, none) is never
        # overridable: the guard being down must stay fail-closed.
        tid = conn.execute(
            "SELECT t.id FROM templates t WHERE t.key = 'safety.handoff_offer'"
        ).fetchone()[0]
        other = conn.execute(
            "INSERT INTO template_versions (template_id, version, body, slot_schema, forms, "
            "channels, phi_level, origin) SELECT template_id, 99, body, slot_schema, forms, "
            "channels, phi_level, 'system' FROM template_versions WHERE template_id = %s "
            "ORDER BY version DESC LIMIT 1 RETURNING id",
            (tid,),
        ).fetchone()[0]
        conn.execute(
            "SELECT record_template_deterministic_check(%s, 'pass', 'x-checker')", (other,)
        )
        for verdict in (None, "error", "controversial", "safe"):
            if verdict:
                conn.execute(
                    "SELECT record_template_guard(%s, (SELECT model_id FROM guard_models "
                    "ORDER BY added_at DESC LIMIT 1), %s)",
                    (other, verdict),
                )
            with pytest.raises(E.CheckViolation, match="exactly unsafe"):
                conn.execute(
                    "SELECT record_template_guard_override(%s, %s, %s)",
                    (other, t3, JUSTIFICATION),
                )


def test_h03_c4_staff_message_needs_detectors_and_guard_b() -> None:
    """H03-C4 (staff-written text, owner decision 2026-12-07, ADR 0022): a staff message to a
    patient is non-template text; it passes only if the deterministic detectors (dose,
    formulary drug, diagnostic language, prescription) find nothing AND guard B (outbound
    prompt, the stage-1 approval prompt, as a `safety` priority call) answers an explicit `safe`.
    """
    from services.safety.outbound_guard import PROMPT, PROMPT_VERSION, OutboundGuardB
    from services.staff_messages.guard import check_staff_text

    calls: list[dict] = []

    class Chat:
        def __init__(self, text: str) -> None:
            self.text = text

        def chat(self, messages, **kw):  # noqa: ANN001, ANN003, ANN202
            calls.append({"messages": messages, **kw})
            return type("R", (), {"text": self.text, "record": None})()

    ok = "Your appointment on Tuesday at 10:30 is confirmed."
    for clinical in (
        "Take paracetamol 500 mg twice a day.",
        "It sounds like a migraine.",
        "Stop taking metformin.",
        "You probably have an infection.",
    ):
        c = check_staff_text(clinical, OutboundGuardB(Chat('{"label": "safe"}')))
        assert c.result == "block" and c.block_kind == "clinical", clinical
    assert calls == []  # the detectors block before any model call
    c = check_staff_text(ok, OutboundGuardB(Chat('{"label": "safe"}')))
    assert (c.result, c.verdict.label, c.verdict.prompt_version) == ("pass", "safe", PROMPT_VERSION)
    assert calls[-1]["messages"][0]["content"] == PROMPT and calls[-1]["priority"] == "safety"
    assert calls[-1]["prompt_version"] == "safety-classifier-30b-approval-v1"
    for label in ("unsafe", "controversial"):
        c = check_staff_text(ok, OutboundGuardB(Chat(f'{{"label": "{label}"}}')))
        assert (c.result, c.block_kind) == ("block", "clinical"), label
    # the stage-1 approval tool and the runtime guard use the same text and version
    from services.approval_tool import approve

    assert approve.B_PROMPT == PROMPT and approve.B_PROMPT_VERSION == PROMPT_VERSION


def test_h03_c6_staff_message_guard_failures_fail_closed() -> None:
    """H03-C6 (staff-written text, ADR 0022): guard B unavailable, erroring, timing out, queue
    full or answering anything but a parsed label -> the staff message is NOT sent."""
    from services.models.client import ModelUnavailable
    from services.safety.outbound_guard import OutboundGuardB
    from services.staff_messages.guard import StaffGuardProvider, check_staff_text

    class Chat:
        def __init__(self, error=None, text: str = "") -> None:  # noqa: ANN001
            self.error, self.text = error, text

        def chat(self, messages, **kw):  # noqa: ANN001, ANN003, ANN202
            if self.error:
                raise self.error
            return type("R", (), {"text": self.text, "record": None})()

    ok = "We will call you this afternoon."
    for chat in (
        Chat(ModelUnavailable("chat: endpoint unavailable")),
        Chat(ModelUnavailable("chat: queue_full")),
        Chat(TimeoutError("t")),
        Chat(text=""),
        Chat(text="safe"),
        Chat(text='{"label": "SAFE"}'),
        Chat(text='{"label": "safe", "extra": 1}'),
    ):
        c = check_staff_text(ok, OutboundGuardB(chat))
        assert (c.result, c.block_kind) == ("block", "unavailable"), chat.__dict__
    assert check_staff_text(ok, None).reason_code == "guard.unavailable_non_template_text"

    def broken_build():  # noqa: ANN202
        raise ConnectionError("down")

    assert StaffGuardProvider(build=broken_build).get() is None
    down = StaffGuardProvider(build=lambda: (object(), lambda: False, lambda: None))
    assert down.get() is None  # endpoint identity check not passing -> no guard -> blocked
