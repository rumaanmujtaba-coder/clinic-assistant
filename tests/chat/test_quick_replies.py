"""Staff quick replies while guard B is unavailable (owner item, 2026-12-22): a CLOSED list of
approved templates, sent by the staff member who owns the conversation through the outbound gate
(deterministic checks, no runtime guard B call), recorded as a staff line and audited. Any other
key is refused. Synthetic data only; no model is called."""

from __future__ import annotations

import os

import psycopg
import pytest

from services.safety.pg import seed_catalog
from services.safety.templates.registry import TemplateError, load_catalog
from services.staff_messages.quick_replies import QUICK_REPLY_KEYS
from tests.chat.fixtures import fake_models
from tests.chat.test_chat_api import _start


@pytest.fixture(scope="session")
def quick_templates(settings, test_db, chat_templates) -> None:
    with psycopg.connect(
        **settings.conn_kwargs("superuser", test_db), autocommit=True,
        options="-c search_path=clinic",
    ) as su:  # fmt: skip
        approver = su.execute(
            "INSERT INTO users (username, password_hash, role, display_name) VALUES "
            "(%s, '$argon2id$v=19$m=65536,t=3,p=4$x$y', 'clinician', 'QR approver') RETURNING id",
            (f"qrapprover-{os.getpid()}",),
        ).fetchone()[0]
        cat = load_catalog()
        for key in QUICK_REPLY_KEYS:
            try:
                seed_catalog(su, approver, {key: cat[key]}, deploy_profile="test")
            except TemplateError:
                pass


class _NoGuard:
    """Fails the test if anything asks guard B."""

    model_id = "never"

    def verdict(self, text):  # noqa: ANN001, ANN202
        raise AssertionError("guard B must not be called for a quick reply")


def _owned(api, factory, language="en"):  # noqa: ANN001, ANN202
    body, ph = _start(api, fake_models(), language=language)
    hs = {"Authorization": f"Bearer {factory.user('front_desk').token}"}
    cid = body["id"]
    assert api.post(f"/frontdesk/conversations/{cid}/takeover", headers=hs).status_code == 200
    return cid, hs, ph


def test_the_list_is_closed_and_every_key_is_a_catalog_template() -> None:
    assert QUICK_REPLY_KEYS == ("staff.quick.call_shortly", "staff.quick.please_hold")
    cat = load_catalog()
    for k in QUICK_REPLY_KEYS:
        t = cat[k]
        assert "chat" in t.channels and t.slots == {} and t.phi_level == "none"


@pytest.mark.parametrize("language", ["en", "ur"])
def test_quick_reply_sent_without_guard_b_recorded_and_audited(
    api,
    factory,
    su,
    quick_templates,
    language,  # noqa: ANN001
) -> None:
    api.app.state.staff_guard_provider = lambda: _NoGuard()
    cid, hs, ph = _owned(api, factory, language)
    r = api.post(f"/frontdesk/conversations/{cid}/quick-replies", headers=hs,
                 json={"key": "staff.quick.call_shortly"})  # fmt: skip
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "sent" and out["mode"] == "human"
    last = out["messages"][-1]
    assert last["role"] == "staff" and last["template_key"] == "staff.quick.call_shortly"
    assert last["author"]
    want = load_catalog()["staff.quick.call_shortly"].forms[language].display
    assert last["text"] == want
    # the patient's own view shows it
    patient = api.get("/chat/conversations/current", headers=ph).json()
    assert patient["messages"][-1]["text"] == want
    assert su.execute(
        "SELECT count(*) FROM chat_messages WHERE conversation_id = %s AND role = 'staff' "
        "AND template_key = 'staff.quick.call_shortly' AND patient_message_id IS NOT NULL",
        (cid,),
    ).fetchone() == (1,)
    details = su.execute(
        "SELECT actor_id, details FROM audit_log WHERE action = 'staff.quick_reply' "
        "AND entity_id = %s",
        (cid,),
    ).fetchone()
    assert details[1]["template_key"] == "staff.quick.call_shortly"
    assert details[1]["staff_user_id"] == details[0] and details[1]["runtime_guard_b"] is False
    assert details[1]["result"] == "pass"
    # the gate decision itself is audited (rule 4) like every outbound message
    assert (
        su.execute(
            "SELECT count(*) FROM audit_log WHERE action = 'patient_message.gate' "
            "AND details->>'template_key' = 'staff.quick.call_shortly' "
            "AND details->>'result' = 'pass'"
        ).fetchone()[0]
        >= 1
    )


@pytest.mark.safety
@pytest.mark.parametrize(
    "key",
    [
        "chat.welcome",
        "safety.emergency_advice",
        "staff.quick.anything",
        "",
        "staff.message",
        "staff.quick.call_shortly ",
        "STAFF.QUICK.PLEASE_HOLD",
    ],
)
def test_only_the_listed_keys_are_accepted(api, factory, su, quick_templates, key) -> None:  # noqa: ANN001
    cid, hs, _ph = _owned(api, factory)
    before = su.execute(
        "SELECT count(*) FROM chat_messages WHERE conversation_id = %s", (cid,)
    ).fetchone()[0]
    r = api.post(f"/frontdesk/conversations/{cid}/quick-replies", headers=hs, json={"key": key})
    assert r.status_code == 422
    assert (
        su.execute(
            "SELECT count(*) FROM chat_messages WHERE conversation_id = %s", (cid,)
        ).fetchone()[0]
        == before
    )


def test_needs_takeover_and_front_desk_role(api, factory, quick_templates) -> None:  # noqa: ANN001
    body, _h = _start(api, fake_models())
    cid = body["id"]
    hs = {"Authorization": f"Bearer {factory.user('front_desk').token}"}
    r = api.post(f"/frontdesk/conversations/{cid}/quick-replies", headers=hs,
                 json={"key": "staff.quick.please_hold"})  # fmt: skip
    assert r.status_code == 409 and r.json()["detail"] == "take_over_first"
    for role in ("admin", "clinician", "nurse"):
        h = {"Authorization": f"Bearer {factory.user(role).token}"}
        r = api.post(f"/frontdesk/conversations/{cid}/quick-replies", headers=h,
                     json={"key": "staff.quick.please_hold"})  # fmt: skip
        assert r.status_code == 403


def test_unapproved_quick_reply_is_not_sent(api, factory, su, quick_templates, monkeypatch) -> None:  # noqa: ANN001
    """If the template is not current in this database the gate refuses: nothing is recorded as
    sent and the front desk sees `blocked`."""
    from services.safety.pg import PgTemplateStore
    from services.safety.templates.registry import TemplateError as TE

    cid, hs, _ph = _owned(api, factory)
    orig = PgTemplateStore.current

    def current(self, key):  # noqa: ANN001, ANN202
        if key == "staff.quick.please_hold":
            raise TE("template.not_approved")
        return orig(self, key)

    monkeypatch.setattr(PgTemplateStore, "current", current)
    r = api.post(f"/frontdesk/conversations/{cid}/quick-replies", headers=hs,
                 json={"key": "staff.quick.please_hold"})  # fmt: skip
    assert r.status_code == 200 and r.json()["status"] == "blocked"
    assert su.execute(
        "SELECT count(*) FROM chat_messages WHERE conversation_id = %s "
        "AND template_key = 'staff.quick.please_hold'",
        (cid,),
    ).fetchone() == (0,)
