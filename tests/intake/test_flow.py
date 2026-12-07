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


# -- widened constrained replies (owner follow-up 2026-12-07, ADR 0024 §2.1) -------------------
@pytest.mark.parametrize(
    ("text", "n"),
    [
        ("option 2", 2), ("Option 2", 2), ("option  2", 2), ("number 3", 3), ("2 number", 2),
        ("#1", 1), ("doosra", 2), ("doosra wala", 2), ("Doosra wala ji", 2), ("pehla", 1),
        ("pehli wali", 1), ("teesra", 3), ("دوسرا", 2), ("دوسرا والا", 2), ("پہلا", 1),
        ("2 نمبر", 2), ("نمبر ۲", 2), ("दूसरा", 2), ("दूसरा वाला", 2), ("second", 2),
        ("the second", None), ("2nd", 2), ("first one", 1), ("haan 2", 2), ("ji doosra", 2),
        ("ہاں دوسرا", 2), ("option 4", None), ("chautha", None),
    ],
)  # fmt: skip
def test_choice_variants_map_to_offered_options(text: str, n: int | None) -> None:
    assert flow.match_choice(text, 3) == n


@pytest.mark.parametrize(
    "text", ["haan", "Haan ji", "ji", "jee haan", "ہاں", "جی ہاں", "theek hai", "ٹھیک ہے",
             "ok", "Yes.", "जी हाँ", "ठीक है"],
)  # fmt: skip
def test_acknowledgement_only_with_exactly_one_option(text: str) -> None:
    assert flow.match_choice(text, 1) == 1
    assert flow.match_choice(text, 2) is None  # which one? ambiguous -> full pipeline
    assert flow.match_question(text, flow.SEVERITY) is None


def test_intake_question_accepts_ordinals() -> None:
    assert flow.match_question("doosra wala", flow.SEVERITY) == "moderate"
    assert flow.match_question("option 3", flow.HISTORY) == "pregnant"
    assert flow.match_question("chautha", flow.ONSET) == "over_week"
    assert flow.match_question("chautha", flow.SEVERITY) is None  # not offered


def test_choice_set_is_closed_and_short() -> None:
    assert all(len(k) <= flow.MAX_CONSTRAINED_LEN for k in flow.CHOICE_REPLIES)
    assert all(v <= flow.MAX_CHOICE for v in flow.CHOICE_REPLIES.values())
    for bare in ("one", "two", "ek", "do", "teen", "no 2", "2 din", "do din", "nahi"):
        assert bare not in flow.CHOICE_REPLIES
