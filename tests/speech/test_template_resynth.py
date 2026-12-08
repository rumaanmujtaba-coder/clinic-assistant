"""Template audio re-synthesis on approval (ADR 0025 §4; Phase 7 part 2 item 9).

Approving a voice-channel template version re-renders its audio for exactly that key/version;
clinic-tts down never blocks an approval (outcome `pending`, warned, audited). The TTS call is a
fake: no network, no container, no model (rule 15). Guard B and A are fakes too."""

from __future__ import annotations

import functools
import types

import pytest

from services.approval_tool import approve as approve_mod
from services.approval_tool.approve import approve_catalog
from services.speech.resynth import RERUN_COMMAND, TtsUnavailable, resynthesise
from tests.safety_core.test_approval_tool import ARecorder, FakeB, _clinician, db  # noqa: F401

pytestmark = pytest.mark.safety

VOICE_KEY = "safety.handoff_offer"  # chat, web, voice
SMS_KEY = "booking.reminder_sms"  # sms only


class FakeTts:
    def __init__(self, up: bool = True) -> None:
        self.up, self.calls = up, []

    def __call__(self, templates: list[dict]) -> dict:
        self.calls.append(templates)
        if not self.up:
            raise TtsUnavailable("exit 1")
        return {"results": [{"key": t["key"], "synthesised": 1, "reused": 0} for t in templates]}


def _resynth(tts: FakeTts, warnings: list[str] | None = None):  # noqa: ANN202
    warn = warnings.append if warnings is not None else (lambda _m: None)
    return functools.partial(resynthesise, post=tts, warn=warn)


def _audits(conn) -> list[tuple]:  # noqa: ANN001
    return conn.execute(
        "SELECT action, entity_id, details->>'version', details->>'code', "
        "details->>'content_sha256' FROM audit_log WHERE action LIKE 'template_audio.%' "
        "ORDER BY seq"
    ).fetchall()


def _approved_version(conn, key: str) -> tuple[int, str]:  # noqa: ANN001
    return conn.execute(
        "SELECT tv.version, tv.content_sha256 FROM template_versions tv JOIN templates t "
        "ON t.id = tv.template_id WHERE t.key = %s AND tv.state = 'approved'",
        (key,),
    ).fetchone()


def test_voice_key_approval_resynthesises_that_key_and_version_only(db) -> None:  # noqa: F811
    _uid, token = _clinician(db)
    tts = FakeTts()
    res = approve_catalog(
        db, token, FakeB(), ARecorder(False, False).ga, keys=[VOICE_KEY], resynth=_resynth(tts)
    )
    assert res[0].status == "approved"
    version, sha = _approved_version(db, VOICE_KEY)
    assert len(tts.calls) == 1 and [t["key"] for t in tts.calls[0]] == [VOICE_KEY]
    sent = tts.calls[0][0]
    assert (sent["version"], sent["content_sha256"]) == (version, sha)
    assert set(sent["forms"]) == {"en", "ur"}  # the TTS form of every language
    assert _audits(db) == [
        ("template_audio.resynthesised", VOICE_KEY, str(version), "template_audio.rendered", sha)
    ]
    # Already approved on the same content: nothing newly approved, nothing re-rendered.
    approve_catalog(
        db, token, FakeB(), ARecorder(False, False).ga, keys=[VOICE_KEY], resynth=_resynth(tts)
    )
    assert len(tts.calls) == 1


def test_non_voice_key_does_not_trigger_resynthesis(db) -> None:  # noqa: F811
    _uid, token = _clinician(db)
    tts = FakeTts()
    res = approve_catalog(
        db, token, FakeB(), ARecorder(False, False).ga, keys=[SMS_KEY], resynth=_resynth(tts)
    )
    assert res[0].status == "approved"
    assert tts.calls == [] and _audits(db) == []


def test_mixed_batch_sends_only_voice_keys(db) -> None:  # noqa: F811
    _uid, token = _clinician(db)
    tts = FakeTts()
    approve_catalog(
        db, token, FakeB(), ARecorder(False, False).ga,
        keys=[SMS_KEY, VOICE_KEY], resynth=_resynth(tts),
    )  # fmt: skip
    assert [[t["key"] for t in c] for c in tts.calls] == [[VOICE_KEY]]


def test_not_approved_key_is_not_resynthesised(db) -> None:  # noqa: F811
    _uid, token = _clinician(db)
    tts = FakeTts()
    res = approve_catalog(
        db, token, FakeB("unsafe"), ARecorder(False, False).ga,
        keys=[VOICE_KEY], resynth=_resynth(tts),
    )  # fmt: skip
    assert res[0].status.startswith("not approved")
    assert tts.calls == [] and _audits(db) == []


def test_tts_down_approval_stands_outcome_pending_and_audited(db) -> None:  # noqa: F811
    _uid, token = _clinician(db)
    tts, warnings, outcomes = FakeTts(up=False), [], []

    def resynth(conn, keys):  # noqa: ANN001, ANN202
        out = _resynth(tts, warnings)(conn, keys)
        outcomes.extend(out)
        return out

    res = approve_catalog(
        db, token, FakeB(), ARecorder(False, False).ga, keys=[VOICE_KEY], resynth=resynth
    )
    assert res[0].status == "approved"
    version, sha = _approved_version(db, VOICE_KEY)  # the approval is committed regardless
    assert [(o.key, o.version, o.status, o.code, o.audited) for o in outcomes] == [
        (VOICE_KEY, version, "pending", "template_audio.tts_unavailable", True)
    ]
    assert _audits(db) == [
        ("template_audio.resynth_pending", VOICE_KEY, str(version),
         "template_audio.tts_unavailable", sha)
    ]  # fmt: skip
    assert len(warnings) == 1 and f"{RERUN_COMMAND} {VOICE_KEY}" in warnings[0]


def test_resynthesise_never_raises(db) -> None:  # noqa: F811
    def boom(_templates):  # noqa: ANN001, ANN202
        raise RuntimeError("unexpected")

    _uid, token = _clinician(db)
    approve_catalog(db, token, FakeB(), ARecorder(False, False).ga, keys=[VOICE_KEY])
    out = resynthesise(db, [VOICE_KEY, "no.such_key"], post=boom, warn=lambda _m: None)
    assert {(o.key, o.status, o.code) for o in out} == {
        (VOICE_KEY, "pending", "template_audio.error"),
        ("no.such_key", "pending", "template.unknown"),
    }


def test_audit_text_free(db) -> None:  # noqa: F811
    _uid, token = _clinician(db)
    approve_catalog(
        db, token, FakeB(), ARecorder(False, False).ga, keys=[VOICE_KEY],
        resynth=_resynth(FakeTts()),
    )  # fmt: skip
    (details,) = db.execute(
        "SELECT details FROM audit_log WHERE action LIKE 'template_audio.%'"
    ).fetchone()
    assert set(details) == {"version", "content_sha256", "code"}


# ---------------------------------------------------------------- CLI --no-resynth
def _seed_cli(conn, monkeypatch, *extra: str) -> list:  # noqa: ANN001
    from scripts.db import seed_templates

    calls: list = []
    monkeypatch.setattr(
        seed_templates, "resynthesise", lambda conn, keys, **kw: calls.append(list(keys)) or []
    )
    _clinician(conn)
    name = conn.info.dbname
    assert seed_templates.main(["--db", name, "--approver", "clin-approver",
                                "--keys", VOICE_KEY, SMS_KEY, *extra]) == 0  # fmt: skip
    return calls


def test_seed_templates_resynth_on_by_default(db, monkeypatch) -> None:  # noqa: ANN001, F811
    # Every newly seed-approved key is handed over; resynthesise filters to voice itself.
    calls = _seed_cli(db, monkeypatch)
    assert len(calls) == 1 and set(calls[0]) == {VOICE_KEY, SMS_KEY}


def test_seed_templates_no_resynth_skips(db, monkeypatch) -> None:  # noqa: ANN001, F811
    assert _seed_cli(db, monkeypatch, "--no-resynth") == []


def _approve_cli(conn, monkeypatch, *extra: str) -> dict:  # noqa: ANN001
    """approve.main with every model-facing piece replaced: no request can reach any model."""
    import services.models.shared as shared

    class Monitor:
        def __init__(self, *_a) -> None:
            pass

        def check(self, _name):  # noqa: ANN001, ANN202
            return types.SimpleNamespace(state="available")

    class NoModel:
        def __init__(self, *_a, **_k) -> None:
            pass

        def chat(self, *_a, **_k):  # noqa: ANN002, ANN003, ANN202
            raise AssertionError("no model may be called")

    seen: dict = {}

    def fake_approve(conn, token, guard_b, guard_a, keys=None, resynth=None):  # noqa: ANN001, ANN202
        seen["resynth"] = resynth
        return []

    monkeypatch.setattr(shared, "EndpointMonitor", Monitor)
    monkeypatch.setattr(shared, "SharedModelClient", NoModel)
    monkeypatch.setattr(approve_mod, "approve_catalog", fake_approve)
    _clinician(conn)
    approve_mod.main(["--db", conn.info.dbname, "--approver", "clin-approver", *extra])
    return seen


def test_approve_cli_resynth_on_by_default(db, monkeypatch) -> None:  # noqa: ANN001, F811
    assert callable(_approve_cli(db, monkeypatch)["resynth"])


def test_approve_cli_no_resynth_skips(db, monkeypatch) -> None:  # noqa: ANN001, F811
    assert _approve_cli(db, monkeypatch, "--no-resynth")["resynth"] is None


# ---------------------------------------------------------------- owner override
def test_single_owner_override_triggers_resynthesis(settings, fresh_db) -> None:  # noqa: ANN001
    from services.approval_tool.owner_override import run_single_owner
    from tests.safety.test_h03_dose_diagnosis_to_patient import (
        JUSTIFICATION,
        OVERRIDE_KEY,
        _override_db,
        _person,
        _seeing_scan,
    )

    _name, conn = _override_db(settings, fresh_db, "clinic_resynth_so")
    with conn:
        _u, tok = _person(conn, "clinician", "rs-owner")
        tts = FakeTts()
        res = run_single_owner(
            conn, OVERRIDE_KEY, tok, JUSTIFICATION, scan=_seeing_scan, resynth=_resynth(tts)
        )
        assert res.status.startswith("approved")
        assert [[t["key"] for t in c] for c in tts.calls] == [[OVERRIDE_KEY]]
        assert tts.calls[0][0]["version"] == res.version
