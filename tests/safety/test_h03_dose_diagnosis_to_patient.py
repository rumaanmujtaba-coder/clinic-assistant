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
