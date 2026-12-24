"""D-1 / D-2 (ADR 0039): neutral test labels in the after-visit summary, and drafting again
after a rejection. Synthetic data only; no model is called (fake drafter, fake guard B). The
checks themselves (deterministic + guard B) are unchanged and run on every draft here."""

from __future__ import annotations

import datetime as dt
import re
import uuid

import pytest

from datasets.synthetic.generator.clinical import PANELS
from services.safety.templates.registry import load_catalog
from services.visit_summary import order_labels as TL
from services.visit_summary.checks import check_avs_text
from services.visit_summary.compose import compose
from services.visit_summary.draft import Step, build_messages, fact_refs
from services.visit_summary.facts import VisitFacts, load_facts
from tests.visit_summary.fixtures import GOOD_STEPS, FakeDrafter, FakeGuard, install

# Words that would reveal a condition or an organ under investigation. None may reach a draft.
CONDITION_WORDS = re.compile(
    r"diabet|thyroid|lipid|cholesterol|renal|kidney|liver|hepat|hiv|sugar|glucose|hba1c|"
    r"ذیابیطس|شوگر|تھائیرائیڈ|گردے|جگر|ایچ آئی وی|کولیسٹرول|ہیپاٹائٹس",
    re.IGNORECASE,
)
CONDITION_NAMED = [
    ("diabetes", "Diabetes panel"),
    ("lipid", "Lipid profile"),
    ("thyroid", "Thyroid function"),
    ("renal", "Renal function"),
    ("lft", "Liver function"),
    ("hiv", "HIV test"),
    (None, "Thyroid panel"),
    (None, "Hepatitis C test"),
]


def _nets() -> dict[str, str]:
    cat = load_catalog()["avs.safety_net"]
    return {k: cat.forms[k].display for k in ("en", "ur")}


def _facts(orders: list[tuple[str | None, str]]) -> VisitFacts:
    return VisitFacts(
        encounter_id=uuid.uuid4(),
        patient_id=uuid.uuid4(),
        patient_name="Synthetic Patient",
        mrn="MRN-SYN-1",
        preferred_language="ur",
        visit_date=dt.date(2031, 1, 2),
        clinician_name="Dr Synthetic Ahmed",
        note_version_id=uuid.uuid4(),
        note_body="Synthetic note. Plan: tests today; review in two weeks.",
        tests=[(uuid.uuid4(), name) for _, name in orders],
        test_kinds=[TL.kind_of(code, name) for code, name in orders],
    )


# -- D-1: unit ---------------------------------------------------------------------------------
@pytest.mark.parametrize("panel", sorted(PANELS))
def test_every_seeded_panel_has_a_curated_kind(panel: str) -> None:
    p = PANELS[panel]
    assert TL.kind_of(p.code, p.display) == "blood"
    assert TL.kind_of(None, p.display) == "blood"  # the name alone is enough too


@pytest.mark.parametrize(("code", "name"), CONDITION_NAMED)
def test_condition_named_test_drafts_pass_and_never_name_the_condition(code, name) -> None:  # noqa: ANN001
    f = _facts([(code, name)])
    steps = [Step(s["en"], s["ur"], "order:x") for s in GOOD_STEPS[:1]]
    for lang in ("en", "ur"):
        text = compose(f, steps, _nets(), lang)
        assert name not in text
        assert not CONDITION_WORDS.search(text), (lang, text)
        guard = FakeGuard("safe")
        chk = check_avs_text(text, guard, _nets()[lang])
        assert chk.result == "pass", (lang, chk)
        assert guard.seen == [text]  # guard B still ran on the exact text
    assert "a blood test" in compose(f, steps, _nets(), "en")
    assert "خون کا ٹیسٹ" in compose(f, steps, _nets(), "ur")
    # the model never sees the recorded name in the facts it is given
    facts_block = build_messages(f)[1]["content"].split("</facts>")[0]
    assert name not in facts_block and not CONDITION_WORDS.search(facts_block)
    assert [t for _, t, _ in fact_refs(f)] == ["Test ordered: a blood test"]


def test_all_seeded_panels_together_pass_with_one_plural_label() -> None:
    f = _facts([(p.code, p.display) for p in PANELS.values()])
    en = compose(f, [], _nets(), "en")
    ur = compose(f, [], _nets(), "ur")
    assert "- Tests ordered: blood tests" in en
    assert "خون کے ٹیسٹ" in ur
    for text, lang in ((en, "en"), (ur, "ur")):
        assert not CONDITION_WORDS.search(text)
        assert check_avs_text(text, FakeGuard("safe"), _nets()[lang]).result == "pass"


def test_unmapped_name_falls_back_to_the_generic_label() -> None:
    f = _facts([(None, "Synthetic Unknown Condition Screen")])
    en, ur = compose(f, [], _nets(), "en"), compose(f, [], _nets(), "ur")
    assert "- Tests ordered: a test ordered by your doctor" in en
    assert "ڈاکٹر کا لکھا ہوا ٹیسٹ" in ur
    assert "Unknown Condition" not in en + ur


def test_mixed_kinds_keep_order_and_plural() -> None:
    f = _facts(
        [("cbc", "Complete blood count"), ("cxr", "Chest X-ray"), ("lipid", "Lipid profile")]
    )
    assert f.test_labels("en") == ["blood tests", "an X-ray"]
    assert f.test_labels("ur") == ["خون کے ٹیسٹ", "ایکسرے"]


def test_labels_name_no_condition_and_urdu_is_urdu_script() -> None:
    for kind, (en1, en2, ur1, ur2) in TL.KINDS.items():
        assert not CONDITION_WORDS.search(" ".join((en1, en2, ur1, ur2))), kind
        assert all(re.search(r"[\u0600-\u06FF]", u) for u in (ur1, ur2)), kind
    for v in (*TL.BY_CODE.values(), *TL.BY_NAME.values()):
        assert v in TL.KINDS


def test_deterministic_checks_are_as_strict_as_before() -> None:
    """The label change does not loosen anything: a condition name typed into the text by an
    edit is still blocked by the deterministic checks before guard B."""
    f = _facts([("diabetes", "Diabetes panel")])
    text = compose(f, [], _nets(), "en").replace("a blood test", "Diabetes panel")
    chk = check_avs_text(text, FakeGuard("safe"), _nets()["en"])
    assert chk.result == "block" and "content.diagnosis" in chk.codes


# -- D-1 / D-2 through the API on Postgres ------------------------------------------------------
def _hs(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _lang(item, lang):  # noqa: ANN001, ANN202
    return next(t for t in item["texts"] if t["language"] == lang)


@pytest.fixture
def named_visit(su, visit):  # noqa: ANN001, ANN201
    """The fixture visit plus seeded condition-named test orders."""
    clin = su.execute("SELECT id FROM users WHERE display_name = 'Dr Avs Clinician'").fetchone()
    pid = visit.patient[0]
    named = (("diabetes", "Diabetes panel"), ("hiv", "HIV test"), ("thyroid", "Thyroid function"))
    for code, name in named:
        su.execute(
            "INSERT INTO orders (patient_id, encounter_id, ordered_by, code, display) "
            "VALUES (%s, %s, %s, %s, %s)",
            (pid, visit.encounter_id, clin[0] if clin else None, code, name),
        )
    return visit


def _draft(api, v, drafter=None):  # noqa: ANN001, ANN202
    d = drafter or FakeDrafter(steps=GOOD_STEPS)
    install(api, d, FakeGuard("safe"))
    r = api.post(
        "/reviews/visit-summaries",
        headers=_hs(v.clinician_token),
        json={"encounter_id": str(v.encounter_id)},
    )
    return r, d


def test_api_condition_named_orders_draft_and_pass(api, named_visit, su) -> None:  # noqa: ANN001
    r, d = _draft(api, named_visit)
    assert r.status_code == 201, r.text
    item = r.json()
    for t in item["texts"]:
        assert t["check"]["result"] == "pass", t
        assert not CONDITION_WORDS.search(t["body"]), t["body"]
    assert "- Tests ordered: blood tests" in _lang(item, "en")["body"]
    # the clinician still sees the recorded names and the labels used
    assert "Diabetes panel" in item["facts"]["tests"]
    assert item["facts"]["test_labels"]["en"] == ["blood tests"]
    facts_block = d.calls[0][1]["content"].split("</facts>")[0]
    assert not CONDITION_WORDS.search(facts_block)
    f = load_facts(su, named_visit.encounter_id)
    assert f.kinds() == ["blood"] * 4


def _reject(api, v, text_id, reason="names a condition"):  # noqa: ANN001, ANN202
    r = api.post(
        f"/reviews/visit-summaries/texts/{text_id}/reject",
        headers=_hs(v.clinician_token),
        json={"reason": reason},
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_draft_again_identical_text_is_flagged_and_needs_confirmation(api, visit, su) -> None:  # noqa: ANN001
    hs = _hs(visit.clinician_token)
    first = _draft(api, visit)[0].json()
    for t in first["texts"]:
        _reject(api, visit, t["id"])
    cand = next(
        c
        for c in api.get("/reviews/visit-summaries/candidates", headers=hs).json()
        if c["encounter_id"] == str(visit.encounter_id)
    )
    assert cand["redraft"] is True and cand["missing_languages"] == ["en", "ur"]
    assert cand["rejection_reasons"]["en"] == "names a condition"
    r, _ = _draft(api, visit)  # same fake model output -> the same text as the rejected one
    assert r.status_code == 201, r.text
    again = r.json()
    assert again["summary_id"] != first["summary_id"]
    en = _lang(again, "en")
    prev = en["previous_rejected"]
    assert prev["identical"] is True and prev["rejection_reason"] == "names a condition"
    assert prev["id"] == _lang(first, "en")["id"] and prev["changes"] == []
    # approval without saying so is refused; nothing is delivered
    r = api.post(f"/reviews/visit-summaries/texts/{en['id']}/approve", headers=hs)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "identical_to_rejected"
    assert (
        su.execute("SELECT state FROM visit_summary_texts WHERE id = %s", (en["id"],)).fetchone()[0]
        == "draft"
    )
    n = su.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'visit_summary.redraft_identical' "
        "AND entity_id = %s",
        (str(again["summary_id"]),),
    ).fetchone()[0]
    assert n == 1
    # with the explicit confirmation it goes through the normal checks and is approved
    r = api.post(
        f"/reviews/visit-summaries/texts/{en['id']}/approve",
        headers=hs,
        json={"confirm_identical_to_rejected": True},
    )
    assert r.status_code == 200, r.text
    det = su.execute(
        "SELECT details FROM audit_log WHERE action = 'visit_summary.delivered' AND entity_id = %s",
        (str(en["id"]),),
    ).fetchone()[0]
    assert det["confirmed_identical_to_rejected"] is True


def test_draft_again_shows_what_changed(api, visit) -> None:  # noqa: ANN001
    hs = _hs(visit.clinician_token)
    first = _draft(api, visit)[0].json()
    en_id = _lang(first, "en")["id"]
    old = _lang(first, "en")["body"].replace("a blood test", "Complete blood count")
    r = api.put(f"/reviews/visit-summaries/texts/{en_id}", headers=hs, json={"body": old})
    assert r.status_code == 200, r.text
    for t in first["texts"]:
        _reject(api, visit, t["id"])
    again = _draft(api, visit)[0].json()
    prev = _lang(again, "en")["previous_rejected"]
    assert prev["identical"] is False
    assert {"op": "-", "line": "- Tests ordered: Complete blood count"} in prev["changes"]
    assert {"op": "+", "line": "- Tests ordered: a blood test"} in prev["changes"]
    # an unchanged, non-identical draft approves without any confirmation
    r = api.post(f"/reviews/visit-summaries/texts/{_lang(again, 'en')['id']}/approve", headers=hs)
    assert r.status_code == 200, r.text


def test_draft_again_only_for_the_rejected_language(api, visit) -> None:  # noqa: ANN001
    hs = _hs(visit.clinician_token)
    first = _draft(api, visit)[0].json()
    r = api.post(f"/reviews/visit-summaries/texts/{_lang(first, 'en')['id']}/approve", headers=hs)
    assert r.status_code == 200, r.text
    _reject(api, visit, _lang(first, "ur")["id"])
    cand = [
        c
        for c in api.get("/reviews/visit-summaries/candidates", headers=hs).json()
        if c["encounter_id"] == str(visit.encounter_id)
    ]
    assert cand and cand[0]["missing_languages"] == ["ur"]
    again = _draft(api, visit)[0].json()
    assert [t["language"] for t in again["texts"]] == ["ur"]
    # both languages live again: nothing more to draft
    r, _ = _draft(api, visit)
    assert r.status_code == 409 and r.json()["detail"] == "summary_exists"
