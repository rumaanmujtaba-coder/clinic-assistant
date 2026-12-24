"""After-visit summary through the API on Postgres (ADR 0034). Fakes only; no model is called."""

from __future__ import annotations

import json

import pytest

from services.visit_summary.compose import compose
from services.visit_summary.draft import build_messages, parse_steps
from services.visit_summary.facts import load_facts
from tests.frontdesk.fixtures import outbox_for
from tests.visit_summary.fixtures import GOOD_STEPS, FakeDrafter, FakeGuard, install, verify


def _hs(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _draft(api, visit, steps=GOOD_STEPS, guard_label="safe"):  # noqa: ANN001, ANN202
    install(api, FakeDrafter(steps=steps), FakeGuard(guard_label))
    r = api.post(
        "/reviews/visit-summaries",
        headers=_hs(visit.clinician_token),
        json={"encounter_id": str(visit.encounter_id)},
    )
    assert r.status_code == 201, r.text
    return r.json()


def _lang(item, lang):  # noqa: ANN001, ANN202
    return next(t for t in item["texts"] if t["language"] == lang)


def test_candidate_listed_then_drafted_with_database_facts(api, visit) -> None:  # noqa: ANN001
    hs = _hs(visit.clinician_token)
    cands = api.get("/reviews/visit-summaries/candidates", headers=hs).json()
    assert str(visit.encounter_id) in {c["encounter_id"] for c in cands}
    item = _draft(api, visit)
    en, ur = _lang(item, "en"), _lang(item, "ur")
    assert en["check"]["result"] == "pass" and ur["check"]["result"] == "pass", item
    # facts from the database, never the model
    assert "with Dr Test Provider" in en["body"].splitlines()[1]  # the encounter's provider
    assert "Tests ordered: a blood test" in en["body"]  # neutral label (D-1, ADR 0039 §1)
    assert "Complete blood count" not in en["body"] and "Complete blood count" not in ur["body"]
    assert "Cardiology" in en["body"] and "Review visit" in en["body"]
    assert "Next appointment:" in en["body"] and "Dr Test Provider" in en["body"]
    assert "1122 or 115" in en["body"] and "1122 یا 115" in ur["body"]
    assert "ملاقات کے بعد کا خلاصہ" in ur["body"]
    # clinical text of the record never appears (referral reason, follow-up instructions, Rx, A:)
    for t in (en["body"], ur["body"]):
        for bad in ("SENTINEL", "amoxicillin", "bronchitis", "500 mg", "128/82"):
            assert bad not in t
    assert item["source_note"]["body"].startswith("S: Cough")
    assert item["dropped_steps"] == 0
    # now queued, and no longer a candidate
    assert item["summary_id"] in {
        i["summary_id"] for i in api.get("/reviews/queue", headers=hs).json()["items"]
    }
    cands = api.get("/reviews/visit-summaries/candidates", headers=hs).json()
    assert str(visit.encounter_id) not in {c["encounter_id"] for c in cands}
    r = api.post(
        "/reviews/visit-summaries", headers=hs, json={"encounter_id": str(visit.encounter_id)}
    )
    assert r.status_code == 409 and r.json()["detail"] == "summary_exists"


def test_unsupported_step_is_dropped_and_counted(api, visit) -> None:  # noqa: ANN001
    steps = [
        *GOOD_STEPS[:1],
        {
            "en": "Attend the physiotherapy session.",
            "ur": "فزیوتھراپی سیشن میں جائیں۔",
            "source": "physiotherapy twice weekly",
        },
    ]
    item = _draft(api, visit, steps)
    assert item["dropped_steps"] == 1
    assert "physiotherapy" not in _lang(item, "en")["body"]


def test_model_dose_in_a_step_is_blocked_and_cannot_be_approved(api, visit, su) -> None:  # noqa: ANN001
    steps = [
        {
            "en": "Take amoxicillin 500 mg three times a day.",
            "ur": "اموکسیسلین دن میں تین بار لیں۔",
            "source": "amoxicillin 500 mg three times a day",
        }
    ]
    item = _draft(api, visit, steps)
    en = _lang(item, "en")
    assert en["check"]["result"] == "block" and en["check"]["block_kind"] == "clinical"
    assert {"content.dose", "content.drug_name"} <= set(en["check"]["codes"])
    r = api.post(
        f"/reviews/visit-summaries/texts/{en['id']}/approve", headers=_hs(visit.clinician_token)
    )
    assert r.status_code == 409 and r.json()["detail"]["code"] == "check_blocked"
    assert (
        su.execute("SELECT state FROM visit_summary_texts WHERE id = %s", (en["id"],)).fetchone()[0]
        == "draft"
    )


def test_approve_each_language_delivers_only_that_language_and_one_sms(api, visit, su) -> None:  # noqa: ANN001
    item = _draft(api, visit)
    hs = _hs(visit.clinician_token)
    tok = verify(api, su, visit.patient)
    ps = {"X-Patient-Session": tok}
    assert api.get("/patient/visit-summaries", headers=ps).json()["summaries"] == []  # nothing yet
    before = len([k for k, _ in outbox_for(su, visit.patient[2]) if k == "avs.ready_sms"])
    r = api.post(f"/reviews/visit-summaries/texts/{_lang(item, 'en')['id']}/approve", headers=hs)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["delivered"] is True and out["sms"]["sent"] is True
    assert _lang(out["item"], "en")["approved_by_name"] == "Dr Avs Clinician"
    mine = api.get("/patient/visit-summaries", headers=ps).json()
    assert len(mine["summaries"]) == 1 and set(mine["summaries"][0]["texts"]) == {"en"}
    assert mine["summaries"][0]["texts"]["en"] == _lang(item, "en")["body"]
    sms = [t for k, t in outbox_for(su, visit.patient[2]) if k == "avs.ready_sms"]
    assert len(sms) == before + 1 and "visit summary is ready" in sms[-1]
    assert "Cough" not in sms[-1] and "Cardiology" not in sms[-1]  # no clinical content by SMS
    # the second language: delivered, no second SMS
    out = api.post(
        f"/reviews/visit-summaries/texts/{_lang(item, 'ur')['id']}/approve", headers=hs
    ).json()
    assert out["sms"]["sent"] is False and out["sms"]["reason_code"] == "sms.already_sent"
    mine = api.get("/patient/visit-summaries", headers=ps).json()
    assert set(mine["summaries"][0]["texts"]) == {"en", "ur"}
    assert (
        len([k for k, _ in outbox_for(su, visit.patient[2]) if k == "avs.ready_sms"]) == before + 1
    )
    # approved = no longer in the queue; a second approval is refused
    assert item["summary_id"] not in {
        i["summary_id"] for i in api.get("/reviews/queue", headers=hs).json()["items"]
    }
    r = api.post(f"/reviews/visit-summaries/texts/{_lang(item, 'en')['id']}/approve", headers=hs)
    assert r.status_code == 409


def test_other_patient_never_sees_the_summary(api, visit, su, world) -> None:  # noqa: ANN001
    item = _draft(api, visit)
    api.post(
        f"/reviews/visit-summaries/texts/{_lang(item, 'en')['id']}/approve",
        headers=_hs(visit.clinician_token),
    )
    other = verify(api, su, world.patients[1])
    assert (
        api.get("/patient/visit-summaries", headers={"X-Patient-Session": other}).json()[
            "summaries"
        ]
        == []
    )
    assert api.get("/patient/visit-summaries").status_code == 401


def test_edit_rechecks_and_blocks_results_and_safety_net_removal(api, visit) -> None:  # noqa: ANN001
    item = _draft(api, visit)
    hs = _hs(visit.clinician_token)
    en = _lang(item, "en")
    url = f"/reviews/visit-summaries/texts/{en['id']}"
    r = api.put(url, headers=hs, json={"body": en["body"] + "\nYour HbA1c was 7.4 %."})
    t = _lang(r.json(), "en")
    assert (
        t["edited"]
        and t["check"]["result"] == "block"
        and "content.lab_value" in t["check"]["codes"]
    )
    r = api.put(
        url,
        headers=hs,
        json={"body": en["body"].replace("a blood test", "a blood test (normal)")},
    )
    assert "content.result_word" in _lang(r.json(), "en")["check"]["codes"]
    no_net = "\n".join(x for x in en["body"].splitlines() if "1122" not in x)
    r = api.put(url, headers=hs, json={"body": no_net})
    assert _lang(r.json(), "en")["check"]["reason_code"] == "avs.safety_net_missing"
    r = api.put(url, headers=hs, json={"body": en["body"] + "\nPlease bring your ID card."})
    t = _lang(r.json(), "en")
    assert t["check"]["result"] == "pass" and t["draft_body"] == en["body"]
    assert api.post(url + "/approve", headers=hs).status_code == 200


def test_guard_b_unsafe_or_missing_blocks(api, visit) -> None:  # noqa: ANN001
    item = _draft(api, visit, guard_label="unsafe")
    en = _lang(item, "en")
    assert (
        en["check"]["reason_code"] == "guard.not_safe" and en["check"]["block_kind"] == "clinical"
    )
    install(api, None, None)  # guard unavailable
    r = api.post(
        f"/reviews/visit-summaries/texts/{en['id']}/approve", headers=_hs(visit.clinician_token)
    )
    assert r.status_code == 409
    assert r.json()["detail"]["block_kind"] == "unavailable"


def test_reject_needs_reason_and_is_never_shown(api, visit, su) -> None:  # noqa: ANN001
    item = _draft(api, visit)
    hs = _hs(visit.clinician_token)
    for t in item["texts"]:
        url = f"/reviews/visit-summaries/texts/{t['id']}/reject"
        assert api.post(url, headers=hs, json={"reason": ""}).status_code == 422
        r = api.post(url, headers=hs, json={"reason": "Wrong follow-up date"})
        assert _lang(r.json(), t["language"])["state"] == "rejected"
    tok = verify(api, su, visit.patient)
    assert (
        api.get("/patient/visit-summaries", headers={"X-Patient-Session": tok}).json()["summaries"]
        == []
    )
    # both rejected: the visit can be drafted again
    cands = api.get("/reviews/visit-summaries/candidates", headers=hs).json()
    assert str(visit.encounter_id) in {c["encounter_id"] for c in cands}


@pytest.mark.parametrize("role", ["nurse", "front_desk", "admin"])
def test_only_clinicians_use_the_review_queue(api, visit, factory, role) -> None:  # noqa: ANN001
    item = _draft(api, visit)
    hs = _hs(factory.user(role).token)
    tid = item["texts"][0]["id"]
    assert api.get("/reviews/queue", headers=hs).status_code == 403
    assert api.get("/reviews/visit-summaries/candidates", headers=hs).status_code == 403
    assert (
        api.post(
            "/reviews/visit-summaries", headers=hs, json={"encounter_id": str(visit.encounter_id)}
        ).status_code
        == 403
    )
    assert (
        api.put(f"/reviews/visit-summaries/texts/{tid}", headers=hs, json={"body": "x"}).status_code
        == 403
    )
    assert api.post(f"/reviews/visit-summaries/texts/{tid}/approve", headers=hs).status_code == 403
    assert (
        api.post(
            f"/reviews/visit-summaries/texts/{tid}/reject", headers=hs, json={"reason": "nope"}
        ).status_code
        == 403
    )


def test_drafting_unavailable_or_unparseable_creates_nothing(api, visit, su) -> None:  # noqa: ANN001
    hs = _hs(visit.clinician_token)
    body = {"encounter_id": str(visit.encounter_id)}
    install(api, None, FakeGuard())
    assert api.post("/reviews/visit-summaries", headers=hs, json=body).status_code == 503
    install(api, FakeDrafter(fail=True), FakeGuard())
    assert (
        api.post("/reviews/visit-summaries", headers=hs, json=body).json()["detail"]
        == "drafting_unavailable"
    )
    install(api, FakeDrafter(raw="not json"), FakeGuard())
    r = api.post("/reviews/visit-summaries", headers=hs, json=body)
    assert r.status_code == 502 and r.json()["detail"] == "draft_unparseable"
    n = su.execute(
        "SELECT count(*) FROM visit_summaries WHERE encounter_id = %s", (visit.encounter_id,)
    ).fetchone()[0]
    assert n == 0


def test_open_encounter_or_unapproved_note_is_refused(api, visit, su, factory) -> None:  # noqa: ANN001
    hs = _hs(visit.clinician_token)
    install(api, FakeDrafter(steps=GOOD_STEPS), FakeGuard())
    open_enc = factory.encounter(visit.patient[0])
    r = api.post("/reviews/visit-summaries", headers=hs, json={"encounter_id": str(open_enc)})
    assert r.status_code == 409 and r.json()["detail"] == "encounter_open"
    su.execute(
        "UPDATE encounters SET status = 'closed', ended_at = now() WHERE id = %s", (open_enc,)
    )
    r = api.post("/reviews/visit-summaries", headers=hs, json={"encounter_id": str(open_enc)})
    assert r.json()["detail"] == "no_approved_note"


def test_audit_trail_has_model_prompt_and_sources(api, visit, su) -> None:  # noqa: ANN001
    item = _draft(api, visit)
    row = su.execute(
        "SELECT model_id, prompt_version, source_links FROM audit_log "
        "WHERE action = 'visit_summary.drafted' "
        "AND entity_id = %s",
        (str(item["summary_id"]),),
    ).fetchone()
    assert row[0] == "fake/30b@rev" and row[1] == "avs-next-steps-v1"
    links = row[2]
    assert f"encounter:{visit.encounter_id}" in links
    assert any(x.startswith("note_version:") and "#chars=" in x for x in links)  # the quoted span
    assert any(x.startswith("order:") for x in links) and any(
        x.startswith("referral:") for x in links
    )
    n = su.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'visit_summary.guard_b' AND patient_id = %s",
        (visit.patient[0],),
    ).fetchone()[0]
    assert n >= 2


def test_prompt_escapes_the_note_and_parser_rules(su, visit) -> None:  # noqa: ANN001
    f = load_facts(su, visit.encounter_id)
    msgs = build_messages(f)
    assert (
        "<note>" in msgs[1]["content"]
        and "F1: Test ordered: a blood test" in msgs[1]["content"]  # D-1 neutral label
    )
    raw = json.dumps(
        {
            "steps": [
                {"en": "ok step", "ur": "not urdu", "source": "F1"},
                {"en": "x" * 300, "ur": "اردو", "source": "F1"},
                {
                    "en": "Bring films.",
                    "ur": "فلمیں لائیں۔",
                    "source": "  BRING   previous x-ray films ",
                },
            ]
        }
    )
    steps, dropped, reasons = parse_steps(raw, f)
    assert dropped == 2 and set(reasons) == {"urdu_not_urdu_script", "too_long"}
    assert steps[0].link.startswith(f"note_version:{f.note_version_id}#chars=")
    text = compose(f, steps, {"en": "NET-EN", "ur": "NET-UR"}, "ur")
    assert text.endswith("NET-UR") and "امراضِ قلب" in text
