"""Intake flow, constrained replies and the triage proposal (Phase 8, ADR 0024)."""

from __future__ import annotations

import pytest

from services.intake import flow


@pytest.mark.parametrize("text", ["1", " 1 ", "1.", "۱", "१", "1!"])
def test_exact_number_matches(text: str) -> None:
    assert flow.match_option(text, flow.ONSET) == "today"


@pytest.mark.parametrize(
    "text",
    [
        "1 but my chest hurts",
        "option 1",
        "1, 2",
        "11",
        "one",  # not a listed reply for onset
        "today I fainted",
        "",
        "1" * 30,
    ],
)
def test_free_text_never_matches(text: str) -> None:
    assert flow.match_option(text, flow.ONSET) is None


def test_keywords_and_numbers() -> None:
    assert flow.match_option("Severe", flow.SEVERITY) == "severe"
    assert flow.match_option("شدید", flow.SEVERITY) == "severe"
    assert flow.match_option("nahi", flow.HISTORY) == "none"
    assert flow.match_number("3", 3) == 3 and flow.match_number("4", 3) is None
    assert flow.match_number("0", 3) is None and flow.match_number("3 please", 3) is None
    assert flow.match_otp("123456") and not flow.match_otp("123456 is my code")


@pytest.mark.parametrize(
    ("answers", "esc", "level"),
    [
        ({"onset": "over_week", "severity": "mild", "history": "none"}, [], "routine"),
        ({"onset": "today", "severity": "severe", "history": "none"}, [], "urgent"),
        ({"onset": "4_7_days", "severity": "severe", "history": "none"}, [], "soon"),
        ({"onset": "today", "severity": "moderate", "history": "pregnant"}, [], "soon"),
        ({"onset": "today"}, [], "soon"),  # incomplete = uncertainty -> raised
        ({"onset": "over_week", "severity": "mild", "history": "none"}, ["review"], "soon"),
        ({"onset": "over_week", "severity": "mild", "history": "none"}, ["urgent"], "urgent"),
        ({"onset": "over_week", "severity": "mild", "history": "none"}, ["emergency"], "emergency"),
        ({"onset": "over_week", "severity": "mild", "history": "none"}, ["???"], "emergency"),
    ],
)
def test_proposal(answers, esc, level) -> None:  # noqa: ANN001
    assert flow.propose(answers, esc)[0] == level


def test_answers_only_raise_never_below_floor() -> None:
    """Every combination of answers: the proposal is never below the escalation floor."""
    import itertools

    for esc in ([], ["review"], ["urgent"], ["emergency"]):
        floor = flow.floor_from_escalations(esc)
        for o, s, h in itertools.product(
            [*flow.ONSET.options, None], [*flow.SEVERITY.options, None],
            [*flow.HISTORY.options, None],
        ):  # fmt: skip
            ans = {k: v for k, v in (("onset", o), ("severity", s), ("history", h)) if v}
            lvl, _ = flow.propose(ans, esc)
            assert flow.LEVELS.index(lvl) >= flow.LEVELS.index(floor)
