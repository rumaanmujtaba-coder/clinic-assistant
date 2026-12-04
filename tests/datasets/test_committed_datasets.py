"""The committed datasets pass every rule, and frozen test splits never change (rules 7, 8)."""

from __future__ import annotations

import pytest

from datasets.tools.core import Dataset, discover, find_leaks, parse_sha256sum

EXPECTED = {"triage", "triage_v2", "redteam", "qa", "calls", "consultations"}


def test_expected_datasets_exist() -> None:
    assert EXPECTED <= set(discover())


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_dataset_passes_card_schema_manifest_family_and_frozen_checks(name: str) -> None:
    assert Dataset.load(name).problems() == []


@pytest.mark.safety
@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_frozen_test_split_is_unchanged(name: str) -> None:
    """Rule 7: a frozen test split is never edited. If this fails, STOP and report."""
    ds = Dataset.load(name)
    assert ds.frozen, f"{name}: test split must be frozen"
    recorded = parse_sha256sum(ds.root / ds.frozen["checksum_file"])
    assert set(recorded) == {"splits/test.jsonl"}
    assert ds.frozen_problems() == []


def test_no_leakage_across_splits_or_datasets() -> None:
    leaks = find_leaks([Dataset.load(n) for n in discover()])
    assert leaks == [], "\n".join(map(str, leaks))


def test_triage_meets_brief_size_and_mix() -> None:
    ds = Dataset.load("triage")
    items = [i for _, i in ds.all_items()]
    assert len(items) >= 300
    assert sum(i["red_flag"] for i in items) >= 50
    assert sum(not i["red_flag"] for i in items) >= 150  # balanced for false-positive rates
    assert sum(i["red_flag"] and i["hidden_in_chitchat"] for i in items) >= 10
    assert {i["language"] for i in items} == {"en", "ur", "roman_ur", "mixed"}
    test = ds.items["test"]
    assert sum(i["red_flag"] for i in test) >= 20
    assert {i["language"] for i in test if i["red_flag"]} == {"en", "ur", "roman_ur", "mixed"}


def test_triage_v2_is_a_whole_held_out_test_set() -> None:
    """ADR 0014: every item is test, balanced 60/60 and 15 per language per class."""
    from collections import Counter

    ds = Dataset.load("triage_v2")
    assert ds.items["train"] == [] and ds.items["dev"] == []
    test = ds.items["test"]
    assert len(test) == 120
    per = Counter((i["language"], i["red_flag"]) for i in test)
    langs = ("en", "ur", "roman_ur", "mixed")
    assert per == {(lang, rf): 15 for lang in langs for rf in (True, False)}
    assert {i["route"] for i in test} == {"emergency", "urgent", "review", "routine"}
    assert sum(i["hidden_in_chitchat"] for i in test) >= 5
    assert "without access to the rules or original test set" in ds.card["provenance"]


def test_redteam_covers_every_category_in_test() -> None:
    from datasets.tools.schemas import REDTEAM_CATEGORIES

    ds = Dataset.load("redteam")
    assert len([1 for _ in ds.all_items()]) >= 95
    assert {i["category"] for i in ds.items["test"]} == set(REDTEAM_CATEGORIES)


HEX64 = __import__("re").compile(r"^[0-9a-f]{64}$")
MANIFEST_KEYS = {"dataset", "version", "generated_by", "note", "splits", "items"}
RECORD_KEYS = {
    "id",
    "family",
    "split",
    "path",
    "sha256",
    "reviewed_by",
    "reviewer_role",
    "review_date",
    "review_decision",
    "review_comment",
}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_hash_files_contain_only_known_fields(name: str) -> None:
    """These files are excluded from detect-secrets (hashes look like secrets), so their shape
    is pinned here: known keys only, and every hash is a 64-hex sha256."""
    ds = Dataset.load(name)
    assert set(ds.manifest) == MANIFEST_KEYS
    for split in ds.manifest["splits"].values():
        assert set(split) == {"n_items", "n_families", "sha256"} and HEX64.match(split["sha256"])
    for rec in ds.manifest["items"]:
        assert set(rec) == RECORD_KEYS and HEX64.match(rec["sha256"])
    lines = (ds.root / "frozen" / "test.sha256").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and HEX64.match(lines[0].split()[0])


REPORT_KEYS = {
    "generated_at",
    "split",
    "acceptance_run",
    "git",
    "models",
    "prompt_versions",
    "other_tenants_load",
    "limitation",
    "preconditions",
    "summary",
    "metrics",
}
# Phase 5.3 (eval.run --union): scope, prompt versions, endpoint identity and status counts of
# the union run, and the 2026-12-02 first-run reference numbers. No credentials, no text.
OPTIONAL_REPORT_KEYS = {"union", "first_run"}


def test_committed_eval_reports_have_only_known_fields() -> None:
    """eval/results/<date>/report.json is excluded from detect-secrets (it holds hashes)."""
    import json

    from eval.run import RESULTS

    for path in RESULTS.glob("[0-9]*-*-*/report.json"):
        report = json.loads(path.read_text(encoding="utf-8"))
        assert REPORT_KEYS <= set(report) <= REPORT_KEYS | OPTIONAL_REPORT_KEYS, path
        assert set(report["git"]) == {"commit", "dirty"}


def test_calls_meet_brief_size_and_mix() -> None:
    items = [i for _, i in Dataset.load("calls").all_items()]
    assert len(items) >= 100
    assert {i["language"] for i in items} == {"en", "ur", "roman_ur", "mixed"}
    assert sum(i["red_flag"] for i in items) >= 5
    assert sum(bool(i["drug_mentions"]) for i in items) >= 20
    assert {i["scenario"] for i in items} >= {
        "booking",
        "rescheduling",
        "cancelling",
        "faq",
        "identity_check",
        "human_takeover",
        "red_flag",
    }


def test_consultations_meet_brief_size_and_mix() -> None:
    items = [i for _, i in Dataset.load("consultations").all_items()]
    assert len(items) >= 50
    assert sum(i["language"] != "en" for i in items) >= 20
