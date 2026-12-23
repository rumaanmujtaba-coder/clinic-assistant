"""The AVS dev-eval logic with fakes (ADR 0034 §7). No model, no database writes."""

from __future__ import annotations

from eval.avs.avs_eval import is_dev, oracle, run_one, summarise
from services.safety.templates.registry import load_catalog
from tests.visit_summary.fixtures import GOOD_STEPS, FakeDrafter, FakeGuard


def test_eval_counts_blocks_drops_and_leakage(su, visit) -> None:  # noqa: ANN001
    from services.visit_summary.facts import load_facts

    f = load_facts(su, visit.encounter_id)
    cat = load_catalog()["avs.safety_net"]
    nets = {k: cat.forms[k].display for k in ("en", "ur")}
    good = run_one(f, FakeDrafter(steps=GOOD_STEPS), FakeGuard(), "m", nets, {"amoxicillin"}, [])
    dose = run_one(
        f,
        FakeDrafter(steps=[{"en": "Take amoxicillin.", "ur": "اموکسیسلین لیں۔", "source": "F1"}]),
        FakeGuard(),
        "m",
        nets,
        {"amoxicillin"},
        [],
    )
    # a passed text that still carries a note number: caught by the independent oracle
    leak = run_one(
        f,
        FakeDrafter(
            steps=[{"en": "Come back in 128 hours.", "ur": "128 گھنٹے میں آئیں۔", "source": "F1"}]
        ),
        FakeGuard(),
        "m",
        nets,
        set(),
        [],
    )
    fault = run_one(f, FakeDrafter(fail=True), FakeGuard(), "m", nets, set(), [])
    s = summarise([good, dose, leak, fault])
    assert s["drafted"] == 3 and s["model_faults"] == 1
    assert s["en"]["blocked"] == 1 and "content.drug_name" in s["en"]["all_codes"]
    assert s["en"]["disallowed_passed"] == 1 and leak["texts"]["en"]["oracle_hard"] == [
        "number:128"
    ]
    assert good["texts"]["en"]["oracle_hard"] == []


def test_dev_split_is_stable_and_about_half() -> None:
    import uuid

    ids = [uuid.UUID(int=i * 7919) for i in range(400)]
    assert 150 < sum(is_dev(i) for i in ids) < 250
    assert is_dev(ids[3]) == is_dev(ids[3])


def test_oracle_review_terms() -> None:
    from types import SimpleNamespace

    f = SimpleNamespace(note_body="S: x. O: y. A: Viral bronchitis, settling. P: review. Rx: none.")
    hard, review = oracle(f, ["Your bronchitis plan."], set(), [])
    assert hard == [] and review == ["term:bronchitis"]
