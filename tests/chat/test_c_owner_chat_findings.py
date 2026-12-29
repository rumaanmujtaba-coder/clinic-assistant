"""Owner chat test 2026-12-23 17:39-17:41 (conversation 6a2e956b), findings C-a to C-f (ADR 0038).

C-a typed MRN + DOB reached the 30B guard and was re-asked; C-b the identity prompt repeated
without a cap; C-c "my blood group is A" started the intake; C-d "hello" was taken as an intake
answer; C-e the classifier saw a lone "It is severe." and raised EMERGENCY (context evaluated, not
adopted); C-f the classifier's
answer was audited only on escalation. English and Urdu; synthetic data; fake models only.
"""

from __future__ import annotations

import pytest

from services.safety.redflag.engine import Route
from tests.chat.fixtures import FakeClassifier, FakeInbound, FakeIntent, fake_models
from tests.chat.test_chat_api import _say, _start
from tests.frontdesk.fixtures import otp_for


class RecClassifier(FakeClassifier):
    """Records what the classifier was shown (text and earlier turns)."""

    def __init__(self, *a, **kw) -> None:  # noqa: ANN002, ANN003
        super().__init__(*a, **kw)
        self.seen: list[tuple[str, tuple[str, ...]]] = []

    def classify(self, text, history=()):  # noqa: ANN001, ANN201
        self.seen.append((text, tuple(history)))
        return super().classify(text, history)


class RecInbound(FakeInbound):
    def __init__(self, label: str = "safe") -> None:
        super().__init__(label)
        self.seen: list[str] = []

    def check(self, text):  # noqa: ANN001, ANN201
        self.seen.append(text)
        return super().check(text)


def _models(intent: str = "other", **kw):  # noqa: ANN003, ANN202
    return fake_models(classifier=kw.pop("classifier", RecClassifier()),
                       inbound=kw.pop("inbound", RecInbound()),
                       intent=FakeIntent(intent, **kw))  # fmt: skip


def _new(out: dict) -> list[str]:
    return [m["template_key"] for m in out["new_messages"] if m["role"] == "assistant"]


def _ddmmyyyy(d) -> str:  # noqa: ANN001
    return d.strftime("%d/%m/%Y")


# -- C-a: typed identity is parsed in code; identifiers never reach a model ---------------------
TYPED = {
    "en": "my MRN is {mrn} and my date of birth is {dob}",
    "ur": "میرا ایم آر این {mrn} ہے اور تاریخ پیدائش {dob} ہے",
}


@pytest.mark.parametrize("lang", ["en", "ur"])
def test_ca_typed_mrn_and_dob_start_the_verification_without_any_model(api, chat_templates, su,
                                                                       world, lang) -> None:  # noqa: ANN001  # fmt: skip
    models = _models("verify_identity")
    body, h = _start(api, models, language=lang)
    ask = "I want to cancel my appointment" if lang == "en" else "مجھے اپنی اپائنٹمنٹ منسوخ کرنی ہے"
    assert _new(_say(api, h, ask))[-1] == "chat.verify_needed"
    pid, mrn, phone, dob = world.patients[0]
    out = _say(api, h, TYPED[lang].format(mrn=mrn, dob=_ddmmyyyy(dob)))
    assert out["action"] == "verify_identity" and _new(out) == ["chat.verify_code_sent"]
    assert out["ui"]["kind"] == "verify" and len(out["ui"]["verification_id"]) >= 16
    # no model saw the identifiers (the classifier and guard B saw the redacted text)
    shown = [t for t, _h in models.classifier.seen] + models.inbound.seen
    assert shown and not any(mrn in t or _ddmmyyyy(dob) in t for t in shown)
    assert any("[MRN]" in t and "[date of birth]" in t for t in shown)
    assert models.intent.calls == 1  # only the first message; none for the typed identity
    # the transcript keeps the redacted text only
    rows = [r[0] for r in su.execute(
        "SELECT body_text FROM chat_messages WHERE conversation_id = %s AND role = 'patient'",
        (body["id"],)).fetchall()]  # fmt: skip
    assert not any(mrn in r for r in rows) and any("[MRN]" in r for r in rows)
    # the code sent to the REGISTERED phone completes the verification through the form's API
    r = api.post("/patient/verify/confirm", json={
        "verification_id": out["ui"]["verification_id"], "code": otp_for(su, phone)})  # fmt: skip
    assert r.json()["status"] == "verified"


@pytest.mark.parametrize("lang", ["en", "ur"])
def test_ca_identity_with_a_red_flag_still_escalates(api, chat_templates, su, lang) -> None:  # noqa: ANN001
    models = _models("verify_identity")
    body, h = _start(api, models, language=lang)
    text = ("DOB 12/03/1990, I have crushing chest pain right now" if lang == "en"
            else "تاریخ پیدائش 12/03/1990، مجھے سینے میں شدید درد ہو رہا ہے")  # fmt: skip
    out = _say(api, h, text)
    assert out["action"].startswith("escalated") and "safety.emergency_advice" in _new(out)
    assert "chat.verify_code_sent" not in _new(out)
    assert not any("12/03/1990" in t for t, _h in models.classifier.seen)


def test_ca_partial_identity_asks_for_the_form(api, chat_templates) -> None:  # noqa: ANN001
    models = _models("verify_identity")
    body, h = _start(api, models)
    out = _say(api, h, "my mobile is 0300-1234567")
    assert _new(out) == ["chat.verify_needed"] and out["ui"] == {"kind": "verify"}
    assert not any("1234567" in t for t in models.inbound.seen)


# -- C-b: the identity prompt is capped -------------------------------------------------------
@pytest.mark.parametrize("lang", ["en", "ur"])
def test_cb_identity_prompt_at_most_twice_then_a_person(api, chat_templates, su, lang) -> None:  # noqa: ANN001
    body, h = _start(api, _models("verify_identity"), language=lang)
    msgs = (["verify me", "please verify", "verify again"] if lang == "en"
            else ["تصدیق کریں", "میری تصدیق کریں", "دوبارہ تصدیق"])  # fmt: skip
    assert _new(_say(api, h, msgs[0])) == ["chat.verify_needed"]
    assert _new(_say(api, h, msgs[1])) == ["chat.verify_needed"]
    out = _say(api, h, msgs[2])
    assert out["action"] == "handoff" and _new(out) == ["safety.handoff_offer"]
    alerts = su.execute(
        "SELECT reason_codes FROM staff_alerts WHERE kind = 'chat_ai_unavailable' "
        "AND session_ref_sha256 = encode(sha256(convert_to((SELECT ref FROM chat_conversations "
        "WHERE id = %s), 'UTF8')), 'hex')", (body["id"],)).fetchall()  # fmt: skip
    assert any("chat.verify_repeat" in r[0] for r in alerts)


# -- C-c: a remark is not a complaint: the intake is offered, not started -----------------------
@pytest.mark.parametrize(("lang", "remark", "yes", "no"), [
    ("en", "my blood group is A", "yes", "no"),
    ("ur", "میرا بلڈ گروپ اے ہے", "جی ہاں", "نہیں"),
])  # fmt: skip
def test_cc_intake_is_offered_and_starts_only_on_yes(api, chat_templates, su, lang, remark,
                                                     yes, no) -> None:  # noqa: ANN001  # fmt: skip
    body, h = _start(api, _models("report_symptoms"), language=lang)
    out = _say(api, h, remark)
    assert out["action"] == "intake_offer" and _new(out) == ["chat.intake_offer"]
    n = lambda: su.execute("SELECT count(*) FROM intake_answers WHERE conversation_id = %s",  # noqa: E731
                           (body["id"],)).fetchone()[0]  # fmt: skip
    assert n() == 0
    out = _say(api, h, no)
    assert out["action"] == "intake_declined" and _new(out) == ["chat.menu"] and n() == 0
    _say(api, h, remark)
    out = _say(api, h, yes)
    assert out["action"] == "intake" and _new(out) == ["intake.onset"]
    # the complaint is the remark the intake was offered for, not the "yes"
    txt = su.execute(
        "SELECT m.body_text FROM intake_answers a JOIN chat_messages m "
        "ON m.id = a.chat_message_id WHERE a.conversation_id = %s AND a.question = 'complaint'",
        (body["id"],),
    ).fetchone()[0]
    assert txt == remark


def test_cc_a_red_flag_symptom_still_starts_the_intake_at_once(api, chat_templates) -> None:  # noqa: ANN001
    models = _models("report_symptoms",
                     classifier=RecClassifier(Route.NURSE_REVIEW, "other_red_flag"))  # fmt: skip
    body, h = _start(api, models)
    out = _say(api, h, "my heart feels strange")
    assert out["action"] == "intake" and _new(out)[-1] == "intake.onset"


@pytest.mark.parametrize(("lang", "text"), [
    ("en", "I have had a sore throat"), ("en", "I have a cough"), ("en", "back pain"),
    ("ur", "مجھے کھانسی ہے"), ("ur", "mujhe bukhar hai"), ("ur", "پیٹ میں درد ہے"),
])  # fmt: skip
def test_cc_a_named_symptom_starts_the_intake_at_once(api, chat_templates, lang, text) -> None:  # noqa: ANN001
    body, h = _start(api, _models("report_symptoms"), language=lang)
    out = _say(api, h, text)
    assert out["action"] == "intake" and _new(out)[-1] == "intake.onset"


# -- C-d: "hello" is not an intake answer ------------------------------------------------------
@pytest.mark.parametrize(("lang", "noise"), [("en", "hello"), ("ur", "السلام علیکم")])
def test_cd_free_text_reasks_once_then_records_unknown(api, chat_templates, su, lang,
                                                       noise) -> None:  # noqa: ANN001  # fmt: skip
    models = _models("report_symptoms")
    body, h = _start(api, models, language=lang)
    assert _say(api, h, "I have a cough")["action"] == "intake"  # a named symptom: at once
    models.intent.intent = "other"
    out = _say(api, h, noise)
    assert out["action"] == "intake_reask" and _new(out) == ["intake.onset"]
    answered = lambda: su.execute(  # noqa: E731
        "SELECT question, answer_code FROM intake_answers WHERE conversation_id = %s "
        "AND question = 'onset'", (body["id"],)).fetchall()  # fmt: skip
    assert answered() == []
    out = _say(api, h, "2")  # a real answer after the re-ask
    assert _new(out) == ["intake.severity"] and answered() == [("onset", "1_3_days")]
    out = _say(api, h, noise)
    assert out["action"] == "intake_reask" and _new(out) == ["intake.severity"]
    out = _say(api, h, noise)  # the second non-answer: unknown (uncertainty), moves on
    assert _new(out) == ["intake.history"]


# -- C-e was evaluated and not adopted (ADR 0038 §4); T-a (ADR 0040 §7) replaced it: an intake
# button answer goes to the deterministic urgency rules and guard B, not to the classifier ------
@pytest.mark.parametrize("lang", ["en", "ur"])
def test_ta_an_intake_button_answer_is_not_sent_to_the_classifier_free_text_is(
    api,
    chat_templates,
    lang,  # noqa: ANN001
) -> None:
    models = _models("report_symptoms")
    body, h = _start(api, models, language=lang)
    complaint = "I have a cough" if lang == "en" else "مجھے کھانسی ہے"
    _say(api, h, complaint)  # a named symptom: the intake starts at once
    _say(api, h, "1")  # onset today
    models.classifier.seen.clear()
    _say(api, h, "3")  # severity: severe
    assert models.classifier.seen == []  # judged by the rules (services.intake.urgency)
    _say(api, h, "it is getting worse" if lang == "en" else "یہ بڑھ رہی ہے")
    text, hist = models.classifier.seen[-1]  # free text: as before, with the earlier turns
    assert text in ("it is getting worse", "یہ بڑھ رہی ہے") and complaint in hist


# -- C-f: every classifier answer is recorded per message, for staff --------------------------
def test_cf_checks_recorded_per_message_and_shown_to_staff(api, chat_templates, su, factory,
                                                           world) -> None:  # noqa: ANN001  # fmt: skip
    models = _models("report_symptoms")
    body, h = _start(api, models)
    _say(api, h, "I have a cough")
    _say(api, h, "1")
    pid, mrn, phone, dob = world.patients[1]
    _say(api, h, f"MRN {mrn} DOB {_ddmmyyyy(dob)}")  # free text during the intake: identity
    rows = su.execute(
        "SELECT m.body_text, c.check_kind, c.model_input, c.outcome FROM chat_message_checks c "
        "JOIN chat_messages m ON m.id = c.chat_message_id WHERE c.conversation_id = %s "
        "ORDER BY c.id", (body["id"],)).fetchall()  # fmt: skip
    by = {}
    for txt, kind, inp, outcome in rows:
        by.setdefault(txt, []).append((kind, inp, outcome))
    assert by["I have a cough"] == [("rules", "none", "routine"),
                                    ("classifier", "message", "routine"),
                                    ("guard_b", "message", "safe")]  # fmt: skip
    assert [k for k, _i, _o in by["1"]] == ["rules", "guard_b"]  # T-a: a button answer
    assert {i for k, i, _o in by["1"] if k != "rules"} == {"option_text"}
    red = next(t for t in by if "[MRN]" in t)
    assert {i for k, i, _o in by[red] if k != "rules"} == {"redacted"}
    # rule 4: each classifier call is an audited AI output with its answer
    n = su.execute("SELECT count(*) FROM audit_log WHERE action = 'redflag.classifier_checked' "
                   "AND entity_id = (SELECT ref FROM chat_conversations WHERE id = %s) "
                   "AND model_id IS NOT NULL AND prompt_version IS NOT NULL",
                   (body["id"],)).fetchone()[0]  # fmt: skip
    assert n == 2  # the complaint and the free text; not the button answer (T-a)
    fd = factory.user("front_desk")
    view = api.get(f"/frontdesk/conversations/{body['id']}",
                   headers={"Authorization": f"Bearer {fd.token}"}).json()  # fmt: skip
    pat = [m for m in view["messages"] if m["role"] == "patient"]
    assert [c["kind"] for c in pat[0]["checks"]] == ["rules", "classifier", "guard_b"]
    assert all("checks" not in m for m in view["messages"] if m["role"] != "patient")
    # the patient's own view never carries checks
    own = api.get("/chat/conversations/current", headers=h).json()
    assert all("checks" not in m for m in own["messages"])
