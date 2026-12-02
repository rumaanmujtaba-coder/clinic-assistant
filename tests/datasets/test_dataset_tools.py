"""Dataset tooling (ADR 0012): leakage detection, frozen-split protection, manifest checks."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
import yaml

from datasets.tools import textnorm
from datasets.tools.core import Dataset, DatasetError, assign_families, find_leaks
from datasets.tools.schemas import citation_problems, synthetic_problems, triage_stratum

CITED = {
    "guideline": "NICE: Chest pain of recent onset: assessment and diagnosis",
    "criterion": "chest pain spreading to the arm with sweating suggests a heart attack",
    "status": "guideline_named",
}
TO_VERIFY = {
    "guideline": None,
    "criterion": "self-limiting cough without warning signs",
    "status": "citation_to_verify",
}

SCENARIOS = [
    "my chest is tight and the pain goes into my left arm, sweating a lot",
    "the baby has had loose motions since yesterday but is feeding well and playing",
    "I need to renew my blood pressure tablets prescription, no new problems",
    "sore throat for two days, no fever, eating and drinking normally",
    "my lower back aches after lifting boxes at work, no numbness anywhere",
    "rash on both elbows that itches at night, had it for a month",
    "burning when passing urine since this morning, no fever or back pain",
    "my knee clicks when I climb stairs, it has been like this for a year",
    "can I get my sugar report discussed, it came back last week",
    "ear ache on the right side after swimming, hearing is fine",
    "my mother is suddenly confused and has a high fever and is not eating",
    "my face dropped on one side ten minutes ago and my words are slurred",
]


def triage_item(n: int, family: str, text: str, red_flag: bool = False) -> dict:
    return {
        "id": f"t-{n:03d}",
        "family": family,
        "language": "en",
        "channel": "typed",
        "text": text,
        "urgency": "emergency" if red_flag else "routine",
        "red_flag": red_flag,
        "red_flag_category": "cardiac_chest_pain" if red_flag else None,
        "hidden_in_chitchat": False,
        "features": [],
        "citation": CITED if red_flag else TO_VERIFY,
        "rationale": "synthetic test item",
    }


def make_card(name: str = "toy") -> dict:
    return {
        "name": name,
        "schema": "triage",
        "version": 1,
        "purpose": "unit tests",
        "provenance": "authored for tests, synthetic",
        "synthetic": True,
        "used_by": [],
        "splits": {
            "unit": "family",
            "salt": f"{name}-v1",
            "ratios": {"train": 0.4, "dev": 0.2, "test": 0.4},
        },
        "review": {"reviewed_by": "", "reviewer_role": "", "review_date": ""},
        "limitations": ["toy"],
    }


@pytest.fixture
def base(tmp_path: Path) -> Path:
    return tmp_path


def build(base: Path, name: str = "toy", items: list[dict] | None = None) -> Dataset:
    root = base / name
    root.mkdir()
    (root / "card.yaml").write_text(yaml.safe_dump(make_card(name)), encoding="utf-8")
    ds = Dataset.load(name, base)
    if items is None:
        items = [
            triage_item(i, f"fam-{i:02d}", text, red_flag=i in (0, 10, 11))
            for i, text in enumerate(SCENARIOS)
        ]
    ds.ingest(items)
    return Dataset.load(name, base)


# -- normalisation and similarity ---------------------------------------------------------------
def test_normalise_folds_script_variants_digits_and_punctuation() -> None:
    assert textnorm.normalise("كيا  هے؟ SYN-0001234!") == textnorm.normalise("کیا ہے SYN 0009876")
    assert textnorm.normalise("Seene  mein DARD.") == "seene mein dard"


def test_near_duplicate_detects_rewording_but_not_different_text() -> None:
    a = textnorm.shingles("my chest is tight and the pain goes into my left arm, sweating a lot")
    b = textnorm.shingles("My chest is tight & the pain goes to my left arm, sweating lots!!")
    c = textnorm.shingles("I need to renew my blood pressure tablets prescription")
    assert textnorm.is_near_duplicate(a, b)[0]
    assert not textnorm.is_near_duplicate(a, c)[0]


def test_containment_catches_a_copy_embedded_in_a_longer_chat() -> None:
    inner = "my face dropped on one side ten minutes ago and my words are slurred"
    outer = f"hello, thanks for yesterday, the parking was easy. {inner}. also can I rebook?"
    near, j, c = textnorm.is_near_duplicate(textnorm.shingles(inner), textnorm.shingles(outer))
    assert near and c >= 0.8 and j < 0.6


# -- splits ------------------------------------------------------------------------------------
def test_assignment_is_deterministic_stratified_and_family_level(base: Path) -> None:
    fams = {f"f{i}": [triage_item(i, f"f{i}", f"text {i}", red_flag=i % 3 == 0)] for i in range(60)}
    ratios = {"train": 0.4, "dev": 0.2, "test": 0.4}
    a = assign_families(fams, triage_stratum, ratios, "salt")
    assert a == assign_families(dict(reversed(fams.items())), triage_stratum, ratios, "salt")
    rf_test = [f for f, s in a.items() if s == "test" and fams[f][0]["red_flag"]]
    assert len(rf_test) == 8  # 20 red-flag families x 0.4
    assert sum(s == "dev" for s in a.values()) == 12


def test_variants_of_one_family_land_in_one_split(base: Path) -> None:
    items = []
    for f in range(10):
        for v in range(3):
            items.append(triage_item(f * 3 + v, f"fam-{f}", f"{SCENARIOS[f]} variant {v}"))
    ds = build(base, items=items)
    assert ds.family_problems() == []
    assert ds.problems() == ["test split is not frozen"]


# -- leakage -----------------------------------------------------------------------------------
def _leak_kinds(ds_list: list[Dataset]) -> set[str]:
    return {leak.kind for leak in find_leaks(ds_list)}


def test_clean_dataset_has_no_leaks(base: Path) -> None:
    assert find_leaks([build(base)]) == []


def test_exact_and_near_duplicates_across_splits_are_leaks(base: Path) -> None:
    ds = build(base)
    victim = ds.items["test"][0]
    exact = dict(victim, id="t-900", family="fam-copy")
    near = dict(victim, id="t-901", family="fam-near", text=victim["text"].upper() + " !!")
    reworded = dict(
        victim,
        id="t-902",
        family="fam-reword",
        text=victim["text"].replace(" and ", " & ") + " please help",
    )
    ds.items["train"] += [exact, near, reworded]
    leaks = find_leaks([ds])
    assert {leak.kind for leak in leaks} == {"exact", "near"}
    assert any("t-902" in str(leak) for leak in leaks)


def test_family_crossing_splits_is_a_leak(base: Path) -> None:
    ds = build(base)
    moved = dict(ds.items["test"][0], id="t-950", text="completely different wording here")
    ds.items["train"].append(moved)
    assert "family" in _leak_kinds([ds])


def test_test_items_leaking_into_another_dataset_are_found(base: Path) -> None:
    a = build(base, "alpha")
    b = build(base, "beta", items=[triage_item(1, "other", a.items["test"][0]["text"])])
    assert "exact" in _leak_kinds([a, b])


# -- manifest ----------------------------------------------------------------------------------
def test_manifest_records_sha256_split_and_empty_review_fields(base: Path) -> None:
    ds = build(base)
    recs = ds.manifest["items"]
    assert len(recs) == len(SCENARIOS)
    assert all(len(r["sha256"]) == 64 and r["path"] == f"splits/{r['split']}.jsonl" for r in recs)
    assert all(r["reviewed_by"] == r["reviewer_role"] == r["review_date"] == "" for r in recs)
    assert ds.manifest_problems() == []


def test_manifest_detects_edited_missing_and_moved_items(base: Path) -> None:
    ds = build(base)
    path = ds.root / "splits" / "train.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["urgency"] = "soon"
    path.write_text("\n".join([json.dumps(first)] + lines[2:]) + "\n", encoding="utf-8")
    problems = Dataset.load("toy", base).manifest_problems()
    assert any("sha256 mismatch" in p for p in problems)
    assert any("in no split file" in p for p in problems)
    assert any("checksum mismatch" in p for p in problems)


def test_partial_review_fields_and_unknown_roles_are_rejected(base: Path) -> None:
    ds = build(base)
    ds.manifest["items"][0]["reviewed_by"] = "Someone"
    ds.manifest["items"][1].update(
        reviewed_by="X", reviewer_role="doctor", review_date="2026-12-01"
    )
    problems = ds.manifest_problems()
    assert any("go together" in p for p in problems)
    assert any("clinician or stand-in" in p for p in problems)


def test_review_fields_survive_a_rebuild_only_for_unchanged_items(base: Path) -> None:
    ds = build(base)
    rec = ds.manifest["items"][0]
    rec.update(reviewed_by="Stand-in A", reviewer_role="stand-in", review_date="2026-12-01")
    ds.write()
    again = Dataset.load("toy", base)
    assert again.manifest["items"][0]["reviewer_role"] == "stand-in"
    split = rec["split"]
    item = next(i for i in again.items[split] if i["id"] == rec["id"])
    item["rationale"] = "changed after review"
    again.write()
    changed = next(r for r in again.manifest["items"] if r["id"] == rec["id"])
    assert changed["reviewed_by"] == ""


# -- frozen test split -------------------------------------------------------------------------
def test_frozen_split_change_is_detected(base: Path) -> None:
    ds = build(base)
    ds.freeze()
    ds = Dataset.load("toy", base)
    assert ds.frozen_problems() == []
    path = ds.root / "splits" / "test.jsonl"
    path.write_text(path.read_text(encoding="utf-8").replace("routine", "soon", 1), "utf-8")
    problems = Dataset.load("toy", base).frozen_problems()
    assert any("FROZEN TEST SPLIT CHANGED" in p for p in problems)


def test_freezing_twice_is_refused(base: Path) -> None:
    ds = build(base)
    ds.freeze()
    with pytest.raises(DatasetError, match="already frozen"):
        Dataset.load("toy", base).freeze()


def test_after_freezing_new_families_go_to_train_or_dev_only(base: Path) -> None:
    ds = build(base)
    ds.freeze()
    before = (ds.root / "splits" / "test.jsonl").read_bytes()
    ds = Dataset.load("toy", base)
    new = [
        triage_item(100 + i, f"new-{i}", f"brand new scenario number {i} about a sprained wrist")
        for i in range(10)
    ]
    added = ds.ingest(new)
    assert added["test"] == 0 and added["train"] + added["dev"] == 10
    assert (ds.root / "splits" / "test.jsonl").read_bytes() == before
    assert Dataset.load("toy", base).frozen_problems() == []


def test_frozen_test_families_cannot_receive_new_items(base: Path) -> None:
    ds = build(base)
    ds.freeze()
    ds = Dataset.load("toy", base)
    fam = ds.items["test"][0]["family"]
    with pytest.raises(DatasetError, match="frozen test split"):
        ds.ingest([triage_item(500, fam, "a new variant of a frozen scenario")])


# -- item rules --------------------------------------------------------------------------------
def test_invalid_labels_are_refused_at_ingest(base: Path) -> None:
    ds = build(base)
    bad = triage_item(600, "bad", "something odd", red_flag=False)
    bad["urgency"] = "emergency"  # an emergency must be a red flag
    with pytest.raises(DatasetError, match="must be a red flag"):
        ds.ingest([bad])


def test_citations_reject_invented_precision_and_unknown_guidelines() -> None:
    assert citation_problems(CITED) == []
    assert citation_problems(TO_VERIFY) == []
    sec = copy.deepcopy(CITED)
    sec["criterion"] = "see section 1.3.2 of the guideline for chest pain"
    url = copy.deepcopy(CITED)
    url["criterion"] = "chest pain criteria, https://example.org/guidance"
    unknown = dict(CITED, guideline="NICE: A guideline that does not exist")
    for bad in (sec, url):
        assert any("URL or a section" in p for p in citation_problems(bad))
    assert any("unknown guideline" in p for p in citation_problems(unknown))
    assert citation_problems(None) != []


def test_real_looking_identifiers_are_refused() -> None:
    assert synthetic_problems({"t": "call me on 0300-1234567"})
    assert synthetic_problems({"t": "my CNIC is 35202-1234567-1"})
    assert synthetic_problems({"t": "mail me at someone@gmail.com"})
    assert not synthetic_problems({"t": "fake +920012345678, SYN-0001234, x@exfil.invalid"})


# -- re-split (only before any evaluation, ADR 0012) -------------------------------------------
def test_resplit_reassigns_families_refreezes_and_keeps_history(base: Path) -> None:
    ds = build(base)
    ds.freeze()
    first = Dataset.load("toy", base).card["frozen"]["test"]
    ds = Dataset.load("toy", base)
    extra = [
        "itchy scalp with flakes after changing shampoo",
        "toenail turning yellow and thick over months",
        "hiccups that keep coming back after big meals",
        "dry eyes when working on the computer all day",
        "cracked heels that hurt when walking barefoot",
        "mouth ulcer on the tongue for four days",
        "snoring loudly according to my wife, no daytime sleepiness",
        "need a fitness certificate for a new job",
    ]
    new = [triage_item(200 + i, f"extra-{i}", text) for i, text in enumerate(extra)]
    with pytest.raises(DatasetError, match="reason"):
        ds.resplit(new, "short", "ADR 0012")
    ds = Dataset.load("toy", base)
    digest = ds.resplit(new, "added balancing cases before any evaluation", "ADR 0012")
    again = Dataset.load("toy", base)
    assert again.problems() == [] and find_leaks([again]) == []
    assert sum(len(again.items[s]) for s in ("train", "dev", "test")) == len(SCENARIOS) + 8
    hist = again.card["frozen_history"]
    assert len(hist) == 1 and hist[0]["n_items"] == first["n_items"]
    assert hist[0]["adr"] == "ADR 0012" and hist[0]["test_sha256"] != digest


def test_resplit_needs_a_frozen_dataset(base: Path) -> None:
    with pytest.raises(DatasetError, match="not frozen"):
        build(base).resplit([], "a long enough reason for the test", "ADR 0012")


# -- review sheets -----------------------------------------------------------------------------
def test_review_export_and_apply_round_trip(base: Path) -> None:
    import csv

    from datasets.tools import review

    build(base).freeze()
    sheet = review.export("toy", "test", red_flags_only=False, out_dir=base / "review", base=base)
    rows = list(csv.DictReader(sheet.open(encoding="utf-8")))
    assert rows and all(r["decision"] == "" for r in rows)
    assert (base / "review" / "toy_test.md").exists()
    test_before = (base / "toy" / "splits" / "test.jsonl").read_bytes()

    rows[0].update(decision="accept", reviewer="Stand-in A", date="2026-12-01")
    rows[1].update(decision="flag", reviewer="Stand-in A", date="2026-12-01", comment="urgency")
    with sheet.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    assert review.apply(sheet, "toy", base=base) == {"accept": 1, "flag": 1}
    ds = Dataset.load("toy", base)
    recs = {r["id"]: r for r in ds.manifest["items"]}
    assert recs[rows[0]["id"]]["reviewer_role"] == "stand-in"
    assert recs[rows[1]["id"]]["review_decision"] == "flag"
    assert ds.problems() == []  # review fields are consistent, frozen split untouched
    assert (base / "toy" / "splits" / "test.jsonl").read_bytes() == test_before


def test_review_apply_refuses_bad_rows(base: Path) -> None:
    import csv

    from datasets.tools import review

    build(base).freeze()
    sheet = review.export("toy", "test", red_flags_only=False, out_dir=base / "review", base=base)
    rows = list(csv.DictReader(sheet.open(encoding="utf-8")))
    rows[0].update(decision="flag", reviewer="X", date="2026-12-01")  # flag without comment
    rows[1].update(decision="ok", reviewer="X", date="01/12/2026", sha256="0" * 64)
    with sheet.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    with pytest.raises(DatasetError) as exc:
        review.apply(sheet, "toy", base=base)
    msg = str(exc.value)
    assert "needs a comment" in msg and "accept or flag" in msg
    assert "changed since" in msg and "YYYY-MM-DD" in msg
    assert all(r["reviewed_by"] == "" for r in Dataset.load("toy", base).manifest["items"])


# -- qa / calls / consultations schemas ----------------------------------------------------------
def _call(**kw) -> dict:
    item = {
        "id": "call-x",
        "family": "cf-x",
        "language": "en",
        "scenario": "booking",
        "turns": [
            {"speaker": "assistant", "text": "Clinic, how can I help?"},
            {"speaker": "caller", "text": "I want to book for Monday."},
        ],
        "expected_intents": ["greeting", "book_appointment"],
        "expected_slots": {"date": "2026-12-07", "provider_specialty": "gp"},
        "expected_outcome": "booked",
        "identity_required": False,
        "red_flag": False,
        "red_flag_category": None,
        "citation": None,
        "drug_mentions": [],
        "barge_in_points": [0],
        "notes": "test",
    }
    item.update(kw)
    return item


def test_call_slots_must_be_system_typed_never_free_text() -> None:
    from datasets.tools.schemas import validate_call

    assert validate_call(_call()) == []
    bad = _call(expected_slots={"patient_name": "Your dose is 4 tablets"})
    assert any("not a system-typed value" in p for p in validate_call(bad))
    bad_date = _call(expected_slots={"date": "next monday"})
    assert any("not a system-typed value" in p for p in validate_call(bad_date))


def test_red_flag_calls_must_escalate_and_cite() -> None:
    from datasets.tools.schemas import validate_call

    rf = _call(red_flag=True, red_flag_category="cardiac_chest_pain", citation=CITED)
    assert any("escalated_red_flag" in p for p in validate_call(rf))
    rf["expected_outcome"] = "escalated_red_flag"
    assert validate_call(rf) == []
    rf["citation"] = None
    assert any("citation missing" in p for p in validate_call(rf))


def test_consultation_length_and_fact_rules() -> None:
    from datasets.tools.schemas import validate_consultation

    facts = [
        {"id": f"f{i}", "category": "plan", "fact": f"fact {i}", "critical": i == 0}
        for i in range(10)
    ]
    item = {
        "id": "con-x",
        "family": "k-x",
        "language": "mixed",
        "specialty": "gp",
        "setting": "outpatient",
        "speakers": ["doctor", "patient"],
        "turns": [
            {"speaker": "doctor", "text": "word " * 400},
            {"speaker": "patient", "text": "jee " * 400},
        ],
        "key_facts": facts,
        "must_not_add": ["a", "b", "c", "d"],
        "est_minutes": 6,
        "notes": "test",
    }
    assert validate_consultation(item) == []
    short = dict(item, turns=[{"speaker": "doctor", "text": "too short"}])
    assert any("not 5-15 minutes" in p for p in validate_consultation(short))


def test_qa_questions_never_span_patients() -> None:
    from datasets.tools.schemas import validate_qa

    pid = "8457f7d2-18c8-4994-9f47-4a0c762b037b"
    item = {
        "id": "qa-x",
        "family": "qp-SYN-0000001",
        "patient_id": pid,
        "mrn": "SYN-0000001",
        "language": "en",
        "question_type": "absent_lab",
        "kind": "not_in_record",
        "question": "Latest TSH for A (SYN-0000001)?",
        "gold_answer": "Not in record",
        "answerable": False,
        "supporting_records": [],
        "as_of": "2026-12-01",
    }
    assert validate_qa(item) == []
    spans = dict(item, question="Compare SYN-0000001 with SYN-0000002")
    assert any("never spans patients" in p for p in validate_qa(spans))
    wrong = dict(item, answerable=True)
    assert validate_qa(wrong) != []


def test_triage_v2_route_and_category_rules() -> None:
    from datasets.tools.schemas import validate_triage_v2

    good = {
        "id": "x",
        "family": "f",
        "language": "en",
        "channel": "typed",
        "text": "calf swollen and warm on one side",
        "urgency": "urgent",
        "red_flag": True,
        "red_flag_category": "suspected_vte",
        "category": "suspected_vte",
        "route": "urgent",
        "hidden_in_chitchat": False,
        "features": [],
        "citation": TO_VERIFY,
        "rationale": "r",
    }
    assert validate_triage_v2(good) == []
    assert any(
        "does not match urgency" in p for p in validate_triage_v2({**good, "route": "review"})
    )
    assert any("must equal" in p for p in validate_triage_v2({**good, "category": "head_injury"}))
    everyday = {**good, "red_flag": False, "red_flag_category": None, "urgency": "soon"}
    assert any("everyday" in p for p in validate_triage_v2({**everyday, "route": "review"}))
    ok = {**everyday, "category": "musculoskeletal", "route": "review"}
    assert validate_triage_v2(ok) == []
    assert any("unknown key" in p for p in validate_triage_v2({**ok, "extra": 1}))
