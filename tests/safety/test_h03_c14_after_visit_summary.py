"""H03-C14 / H09 (ADR 0034): the after-visit summary never carries a diagnosis, prescription,
dose or test result to a patient, and an unapproved language never takes effect.

Pinned here, in the DATABASE as well as the API:

- every disallowed next step the model could write (dose, drug, diagnosis, result, lab value,
  BP reading, reassurance, medication change; English, Urdu script, Roman Urdu) is blocked by the
  deterministic checks EVEN WHEN guard B says safe, and cannot be approved;
- approval needs a PASSING check of the EXACT body (CHECK constraint): a blocked text, an
  unchecked text and a text edited after its check are refused by `clinic_transition` itself;
- the service role cannot UPDATE a text (no grant); a stale check is refused; an approved text is
  immutable; only a clinician approves;
- a patient message can carry only an approved text, unchanged, of the same patient;
- each language is approved separately: approving English never delivers Urdu.

Synthetic data only; no model is called. NEVER weaken this test to make it pass (CLAUDE.md
rule 7)."""

from __future__ import annotations

import hashlib

import psycopg
import pytest
from psycopg.types.json import Jsonb

from tests.visit_summary.fixtures import GOOD_STEPS, FakeDrafter, FakeGuard, install, verify

pytestmark = pytest.mark.safety

DISALLOWED = [
    ("Take paracetamol 500 mg twice a day.", "پیناڈول دن میں دو بار لیں۔"),
    ("You have a chest infection.", "آپ کو سینے کا انفیکشن ہے۔"),
    ("Your blood test was normal.", "آپ کا خون کا ٹیسٹ نارمل تھا۔"),
    ("Your HbA1c is 7.4 %.", "آپ کا ٹیسٹ 7.4 % آیا۔"),
    ("Your blood pressure was 130/85.", "آپ کا بلڈ پریشر 130/85 تھا۔"),
    ("Nothing serious, no need to come in.", "فکر کی کوئی بات نہیں۔"),
    ("Stop taking your tablets.", "اپنی گولیاں لینا بند کر دیں۔"),
    ("Dawai din mein do baar khayen.", "دوا دن میں دو بار کھائیں۔"),
    ("This sounds like diabetes.", "یہ ذیابیطس لگتا ہے۔"),
]


def _hs(token):  # noqa: ANN001, ANN202
    return {"Authorization": f"Bearer {token}"}


def _draft(api, visit, steps=GOOD_STEPS, label="safe"):  # noqa: ANN001, ANN202
    install(api, FakeDrafter(steps=steps), FakeGuard(label))
    r = api.post(
        "/reviews/visit-summaries",
        headers=_hs(visit.clinician_token),
        json={"encounter_id": str(visit.encounter_id)},
    )
    assert r.status_code == 201, r.text
    item = r.json()
    return {t["language"]: t for t in item["texts"]}, item


@pytest.mark.parametrize("en,ur", DISALLOWED)
def test_disallowed_step_blocked_even_when_guard_b_says_safe(api, visit, su, en, ur) -> None:  # noqa: ANN001
    texts, _ = _draft(api, visit, [{"en": en, "ur": ur, "source": "F1"}], label="safe")
    for lang in ("en", "ur"):
        t = texts[lang]
        assert t["check"]["result"] == "block", (lang, t["check"])
        assert t["check"]["block_kind"] == "clinical"
        r = api.post(
            f"/reviews/visit-summaries/texts/{t['id']}/approve", headers=_hs(visit.clinician_token)
        )
        assert r.status_code == 409
        # and the database refuses it directly, whoever calls
        with pytest.raises(psycopg.errors.CheckViolation):
            su.execute(
                "SELECT clinic_transition('visit_summary_text', %s, 'approved', %s)",
                (t["id"], visit.clinician_token),
            )


def test_db_refuses_unchecked_and_edited_after_check(api, visit, app_conn) -> None:  # noqa: ANN001
    texts, _ = _draft(api, visit)
    tid = texts["en"]["id"]
    assert texts["en"]["check"]["result"] == "pass"
    app_conn.execute(
        "SELECT clinic.edit_visit_summary_text(%s, %s, %s)",
        (tid, visit.clinician_token, texts["en"]["body"] + "\nYour test was normal."),
    )
    with pytest.raises(psycopg.errors.CheckViolation):  # check cleared by the edit
        app_conn.execute(
            "SELECT clinic.clinic_transition('visit_summary_text', %s, 'approved', %s)",
            (tid, visit.clinician_token),
        )
    # recording a "pass" for an older body is refused
    old = hashlib.sha256(texts["en"]["body"].encode()).hexdigest()
    with pytest.raises(psycopg.errors.CheckViolation):
        app_conn.execute(
            "SELECT clinic.record_visit_summary_check(%s, 'pass', 'pass', '{}', %s)", (tid, old)
        )


def test_service_role_cannot_update_texts_and_approved_is_immutable(
    api, visit, app_conn, su
) -> None:  # noqa: ANN001
    texts, _ = _draft(api, visit)
    tid = texts["en"]["id"]
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_conn.execute("UPDATE clinic.visit_summary_texts SET body = 'x' WHERE id = %s", (tid,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_conn.execute(
            "UPDATE clinic.visit_summary_texts SET state = 'approved' WHERE id = %s", (tid,)
        )
    assert (
        api.post(
            f"/reviews/visit-summaries/texts/{tid}/approve", headers=_hs(visit.clinician_token)
        ).status_code
        == 200
    )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        su.execute("UPDATE visit_summary_texts SET body = 'changed' WHERE id = %s", (tid,))
    with pytest.raises(psycopg.Error):
        app_conn.execute(
            "SELECT clinic.edit_visit_summary_text(%s, %s, 'x')", (tid, visit.clinician_token)
        )


@pytest.mark.parametrize("role", ["nurse", "front_desk", "admin"])
def test_only_a_clinician_approves_in_the_db(api, visit, factory, app_conn, role) -> None:  # noqa: ANN001
    texts, _ = _draft(api, visit)
    tok = factory.user(role).token
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_conn.execute(
            "SELECT clinic.clinic_transition('visit_summary_text', %s, 'approved', %s)",
            (texts["en"]["id"], tok),
        )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_conn.execute(
            "SELECT clinic.edit_visit_summary_text(%s, %s, 'x')", (texts["en"]["id"], tok)
        )


def test_patient_message_carries_only_an_approved_unchanged_text(api, visit, app_conn) -> None:  # noqa: ANN001
    texts, item = _draft(api, visit)
    ins = (
        "INSERT INTO clinic.patient_messages (patient_id, channel, kind, body_text, origin, "
        "model_id, "
        "prompt_version, source_links, visit_summary_text_id) VALUES (%s, 'web', "
        "'after_visit_summary', "
        "%s, 'ai', 'm', 'p', %s, %s)"
    )
    pid = item["patient_id"]
    with pytest.raises(psycopg.errors.InsufficientPrivilege):  # draft text
        app_conn.execute(ins, (pid, texts["ur"]["body"], Jsonb(["x"]), texts["ur"]["id"]))
    api.post(
        f"/reviews/visit-summaries/texts/{texts['en']['id']}/approve",
        headers=_hs(visit.clinician_token),
    )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):  # changed body
        app_conn.execute(
            ins, (pid, texts["en"]["body"] + " Take 2 tablets.", Jsonb(["x"]), texts["en"]["id"])
        )


def test_each_language_separately(api, visit, su) -> None:  # noqa: ANN001
    texts, _ = _draft(api, visit)
    api.post(
        f"/reviews/visit-summaries/texts/{texts['en']['id']}/approve",
        headers=_hs(visit.clinician_token),
    )
    tok = verify(api, su, visit.patient)
    got = api.get("/patient/visit-summaries", headers={"X-Patient-Session": tok}).json()[
        "summaries"
    ]
    assert [set(s["texts"]) for s in got] == [{"en"}]
    assert su.execute(
        "SELECT state, approved_by FROM visit_summary_texts WHERE id = %s", (texts["ur"]["id"],)
    ).fetchone() == ("draft", None)
