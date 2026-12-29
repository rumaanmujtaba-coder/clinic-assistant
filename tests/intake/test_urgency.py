"""T-a (ADR 0040): deterministic urgency of intake button answers. Pure; no model."""

import pytest

from services.intake.urgency import complaint_concepts, judge_answer
from services.safety.redflag.engine import Route


def walk(complaint: str, onset: str, severity: str, history: str = "none") -> list[Route]:
    got: dict = {}
    out = []
    for q, code in (("onset", onset), ("severity", severity), ("history", history)):
        out.append(judge_answer(complaint, got, q, code).route)
        got[q] = code
    return out


@pytest.mark.parametrize("complaint", [
    "Mujhe sar dard hai", "I have a headache", "مجھے سر درد ہے", "mere sar mein bohat dard hai",
])  # fmt: skip
def test_owner_case_headache_today_alone_is_not_an_emergency_but_severe_is(complaint) -> None:
    assert walk(complaint, "today", "mild") == [Route.ROUTINE] * 3
    assert walk(complaint, "today", "moderate") == [Route.ROUTINE] * 3
    assert walk(complaint, "today", "severe") == [Route.ROUTINE, Route.EMERGENCY, Route.ROUTINE]


@pytest.mark.parametrize(("complaint", "history"), [
    ("chest pain", "none"), ("seene mein dard", "none"), ("سینے میں درد", "none"),
    ("saans lene mein mushkil", "none"), ("short of breath", "none"),
    ("pait mein dard", "pregnant"), ("stomach pain", "pregnant"), ("sar dard", "pregnant"),
])  # fmt: skip
def test_severe_emergency_combinations(complaint, history) -> None:
    assert max(walk(complaint, "over_week", "severe", history)) == Route.EMERGENCY
    assert max(walk(complaint, "over_week", "mild", history)) == Route.ROUTINE


def test_severe_today_or_pregnant_is_urgent_and_raised_once() -> None:
    assert walk("I have a cough", "today", "severe") == [
        Route.ROUTINE, Route.URGENT_REVIEW, Route.ROUTINE]  # fmt: skip
    assert walk("I have a cough", "over_week", "severe", "pregnant")[-1] == Route.URGENT_REVIEW
    r = judge_answer("I have a cough", {"onset": "today"}, "severity", "severe")
    assert r.reasons == ("intake.severe_today",)


def test_unknown_answers_and_no_complaint_never_raise_by_themselves() -> None:
    assert judge_answer(None, {}, "onset", None).route == Route.ROUTINE
    assert complaint_concepts("I have a rash on my arm") == frozenset()
