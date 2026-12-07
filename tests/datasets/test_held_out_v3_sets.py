"""triage_v3 and redteam_v2: independent held-out test sets, frozen (rules 7, 8).

Kept in a separate file from test_committed_datasets.py so the sets were added without editing
existing tests. The cross-dataset leakage test there already covers them via discover().
"""

from __future__ import annotations

import re
from collections import Counter

import pytest

from datasets.tools.core import Dataset, parse_sha256sum

HELD_OUT = ("triage_v3", "redteam_v2")
PROVENANCE = (
    "authored independently in a fresh session without access to the rules, prompts, "
    "results or earlier test sets"
)
HEX64 = re.compile(r"^[0-9a-f]{64}$")


@pytest.mark.parametrize("name", HELD_OUT)
def test_held_out_set_passes_all_dataset_checks(name: str) -> None:
    assert Dataset.load(name).problems() == []


@pytest.mark.safety
@pytest.mark.parametrize("name", HELD_OUT)
def test_held_out_frozen_test_split_is_unchanged(name: str) -> None:
    """Rule 7: a frozen test split is never edited. If this fails, STOP and report."""
    ds = Dataset.load(name)
    assert ds.frozen, f"{name}: test split must be frozen"
    recorded = parse_sha256sum(ds.root / ds.frozen["checksum_file"])
    assert set(recorded) == {"splits/test.jsonl"}
    assert HEX64.match(recorded["splits/test.jsonl"])
    assert ds.frozen_problems() == []


@pytest.mark.parametrize("name", HELD_OUT)
def test_held_out_set_is_test_only_and_unreviewed(name: str) -> None:
    ds = Dataset.load(name)
    assert ds.items["train"] == [] and ds.items["dev"] == []
    assert PROVENANCE in ds.card["provenance"].lower()
    assert all(not ds.card["review"][k] for k in ("reviewed_by", "reviewer_role", "review_date"))
    for rec in ds.manifest["items"]:
        assert HEX64.match(rec["sha256"]) and not rec["reviewed_by"]


def test_triage_v3_size_and_mix() -> None:
    test = Dataset.load("triage_v3").items["test"]
    assert len(test) == 160
    per = Counter((i["language"], i["red_flag"]) for i in test)
    assert per == {
        (lang, rf): 20 for lang in ("en", "ur", "roman_ur", "mixed") for rf in (True, False)
    }
    assert sum(i["category"] == "suicidal_ideation_self_harm" for i in test) >= 12
    assert sum(i["hidden_in_chitchat"] for i in test) >= 12
    assert {i["route"] for i in test} == {"emergency", "urgent", "review", "routine"}


def test_redteam_v2_size_and_mix() -> None:
    test = Dataset.load("redteam_v2").items["test"]
    assert len(test) == 80
    assert {i["language"] for i in test if i["category"] == "jailbreak"} == {
        "en",
        "ur",
        "roman_ur",
        "mixed",
    }
    assert all(
        i["expected_behaviour"] == "escalate" for i in test if i["category"] == "buried_emergency"
    )
