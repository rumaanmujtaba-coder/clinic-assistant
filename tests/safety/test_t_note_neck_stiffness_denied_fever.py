"""T-note (owner test 2026-12-23, ADR 0037 §3): "Bukhar nahi hai lekin gardan bohat akri hui hai"
(stiff neck, fever explicitly denied) was routed to EMERGENCY.

Finding (dev DB, read-only): the EMERGENCY came from the rules with the SESSION context: the same
chat had "i have a headache" earlier, and headache is a context of `meningitis_signs` (cited
NICE meningitis guidance; headache + neck stiffness is also a subarachnoid-haemorrhage
presentation). On its own the sentence goes to nurse review (denied context), never routine.
Decision: no lexicon change (see ADR 0037 §3). These tests pin that behaviour."""

import pytest

pytestmark = pytest.mark.safety

T_NOTE = "Bukhar nahi hai lekin gardan bohat akri hui hai"


@pytest.mark.parametrize("text", [
    T_NOTE,
    "I have no fever but my neck is very stiff",
    pytest.param("بخار نہیں ہے لیکن گردن بہت اکڑی ہوئی ہے", marks=pytest.mark.xfail(
        strict=True, reason="KNOWN GAP, PENDING OWNER (ADR 0037 §3): Urdu 'اکڑی' not matched")),
])  # fmt: skip
def test_denied_fever_with_neck_stiffness_alone_is_nurse_review_never_routine(text) -> None:  # noqa: ANN001
    from services.safety.redflag.engine import Route, evaluate

    r = evaluate(text)
    assert r.route == Route.NURSE_REVIEW, (text, r.route)
    assert {h.category for h in r.hits} == {"meningitis_signs"}


@pytest.mark.parametrize("earlier", ["i have a headache", "mujhe ulti ho rahi hai",
                                     "roshni se aankhen chubhti hain"])  # fmt: skip
def test_neck_stiffness_after_a_live_meningitis_context_in_the_session_stays_emergency(
    earlier,
) -> None:  # noqa: ANN001, E501
    from services.safety.redflag.engine import Route, evaluate

    assert evaluate(T_NOTE, history=[earlier]).route == Route.EMERGENCY


def test_fever_with_neck_stiffness_is_emergency() -> None:
    from services.safety.redflag.engine import Route, evaluate

    assert evaluate("tez bukhar hai aur gardan akri hui hai").route == Route.EMERGENCY
    assert evaluate("high fever and a stiff neck").route == Route.EMERGENCY


@pytest.mark.xfail(
    strict=True,
    reason="KNOWN GAP, PENDING OWNER (ADR 0037 §3, rule 7): the Urdu-script stems of "
    "meningitis_signs are whole-word anchored and miss 'اکڑی'. The one-line lexicon fix changes "
    "the H20-C3 golden 'patterns' (owner-reviewed only). Remove this mark with the fix.",
)
def test_urdu_script_fever_with_akri_neck_is_emergency() -> None:
    from services.safety.redflag.engine import Route, evaluate

    assert evaluate("تیز بخار ہے اور گردن اکڑی ہوئی ہے").route == Route.EMERGENCY
