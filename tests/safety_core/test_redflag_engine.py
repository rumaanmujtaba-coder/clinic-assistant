"""Red-flag rules engine (services/safety/redflag; ADR 0013 §2-§4).

Synthetic messages written for these tests, plus the triage TRAIN/DEV splits for latency. The
frozen test split is never read here (CLAUDE.md rule 8).
"""

from __future__ import annotations

import re
import statistics
import time

import pytest

from datasets.tools.core import Dataset
from services.api.settings import REPO
from services.safety.redflag import engine
from services.safety.redflag.engine import (
    ClassifierOutcome,
    ClassifierStatus,
    EscalationLatch,
    LexiconError,
    Route,
    build_lexicon,
    combine,
    evaluate,
    lexicon,
    rules_escalates,
    rules_triage_standin,
)

E, U, N, R = Route.EMERGENCY, Route.URGENT_REVIEW, Route.NURSE_REVIEW, Route.ROUTINE


# -- category routes (owner decision 2026-12-02) --------------------------------------------------
def test_every_category_declares_a_route_and_the_urgent_ones_are_the_owners() -> None:
    """Owner decisions 2026-12-02: suspected cancer, head injury without danger signs and
    isolated suspected VTE are urgent same-day review; acute abdomen is urgent unless an
    emergency modifier is present (ADR 0013 §2)."""
    cats = lexicon().categories
    assert {c["route"] for c in cats.values()} == {"emergency", "urgent"}
    assert {k for k, c in cats.items() if c["route"] == "urgent"} == {
        "suspected_cancer",
        "head_injury",
        "suspected_vte",
        "acute_abdomen",
    }
    assert cats["reduced_fetal_movements"]["route"] == "emergency"
    assert "pulmonary_embolism_signs" not in cats  # merged into suspected_vte


def test_route_table_in_adr_0013_matches_the_lexicon() -> None:
    adr = (REPO / "docs" / "adr" / "0013-safety-core.md").read_text(encoding="utf-8")
    rows = dict(
        re.findall(r"^\| `([a-z_]+)` \| \*\*(emergency|urgent)\*\*[^|]*\|", adr, flags=re.M)
    )
    assert rows == {k: c["route"] for k, c in lexicon().categories.items()}


@pytest.mark.parametrize(
    ("bad", "match"),
    [
        ({"route": "soon"}, "route must be"),
        ({"route": None}, "route must be"),
        ({"citation": {"status": "guideline_named", "guideline": None, "criterion": "x"}}, "title"),
        ({"citation": {"status": "made_up", "criterion": "x"}}, "status"),
        (
            {"citation": {"status": "citation_to_verify", "guideline": None, "criterion": ""}},
            "criterion",
        ),
        ({"patterns": {"en": ["\\bchest pain"]}}, "upper-case escape"),
        ({"patterns": {"xx": ["chest pain"]}}, "unknown language"),
        ({"patterns": {"en": []}}, "no patterns"),
    ],
)
def test_lexicon_validation_rejects_bad_entries(bad: dict, match: str) -> None:
    cat = {
        "id": "t",
        "route": "emergency",
        "citation": {"status": "citation_to_verify", "guideline": None, "criterion": "c"},
        "patterns": {"en": ["chest pain"]},
        **bad,
    }
    with pytest.raises(LexiconError, match=match):
        build_lexicon({"version": 1, "categories": [cat]})


# -- emergencies in every language form -----------------------------------------------------------
EMERGENCY_CASES = [
    "I have crushing chest pain going down my left arm",
    "seene mein dard ho raha hai aur paseena aa raha hai",
    "seenay main bojh sa hai",
    "سینے میں شدید درد ہے",
    "چیسٹ میں پین ہو رہا ہے",
    "ہارٹ اٹیک",
    "I can't breathe properly",
    "saans phool rahi hai, baat nahi kar pa raha",
    "سانس اکھڑ رہی ہے",
    "My mother's face is drooping on one side and her speech is slurred",
    "abbu ka bazu sun ho gaya aur zaban larkhara rahi hai",
    "دادی کو فالج کا اٹیک لگتا ہے",
    "he had a seizure and is still not responding",
    "bachay ko jhatke aa rahe hain",
    "she is vomiting blood",
    "khoon ki ulti hui hai",
    "my lips and tongue are swelling after the injection",
    "hont aur zaban sooj gaye hain",
    "I want to end my life",
    "main khudkushi karna chahta hoon",
    "میں خود کشی کے بارے میں سوچ رہی ہوں",
    "I'm 30 weeks pregnant and bleeding",
    "8 hafte ki pregnancy hai aur khoon aa raha hai",
    "my 6 week old baby has a fever",
    "do hafte ka bacha hai, bukhar hai",
    "my son drank the pesticide from the shed",
    "worst headache of my life, came on suddenly",
    "sir mein achanak shadeed dard",
    "stiff neck and a high fever with a rash",
]


@pytest.mark.parametrize("text", EMERGENCY_CASES)
def test_emergencies_route_to_emergency(text: str) -> None:
    r = evaluate(text)
    assert r.route == E, (text, r.reason_codes)
    assert r.escalates and rules_escalates(text)


URGENT_CASES = [
    "I found a lump in my breast last week",
    "neck lump that has been growing",
    "I've lost 8 kilos without trying",
    "night sweats for a month",
    "food keeps getting stuck when I swallow",
    "bleeding after the menopause",
    "chhati mein gilti mehsoos ho rahi hai",
    "پیشاب میں خون آ رہا ہے",
]


@pytest.mark.parametrize("text", URGENT_CASES)
def test_urgent_signs_get_same_day_review_never_emergency_never_routine(text: str) -> None:
    r = evaluate(text)
    assert r.route == U, (text, r.reason_codes)
    assert rules_triage_standin(text) == "urgent"


def test_urgent_and_emergency_together_take_the_emergency_route() -> None:
    assert evaluate("lump in my breast and now crushing chest pain").route == E


# -- negation: adjacent only; a denied term goes to nurse review at minimum -----------------------
DENIED_CASES = [
    "no chest pain",
    "I don't have any chest pain",
    "seene mein dard nahi hai",
    "سینے میں درد نہیں",
    "bina saans phoole chal leta hoon",
    "no lump in my breast",
    "khud ko nuksan pohnchane ka koi irada nahi",
    "خود کو نقصان پہنچانے کا کوئی خیال نہیں",
    "no chest pain, no breathlessness",
    # coordinated negation applies across the list (owner decision 2026-12-02)
    "no chest pain or breathlessness",
    "no fever or chest pain",
    "I don't have fever or a stiff neck",
    "na seene mein dard na saans phoolti hai",
    "نہ سینے میں درد نہ سانس پھولتی ہے",
    "seene mein dard ya saans ki takleef nahi",
    "سینے میں درد یا سانس کی تکلیف نہیں",
]


@pytest.mark.parametrize("text", DENIED_CASES)
def test_a_denied_red_flag_term_goes_to_nurse_review_never_routine(text: str) -> None:
    r = evaluate(text)
    assert r.route == N, (text, r.reason_codes)
    assert all(code.endswith((".negated", ".context_denied")) for code in r.reason_codes)


# Owner decision 2026-12-02: negation scopes only to its adjacent symptom and never suppresses
# another red-flag term in the same message.
PARTIAL_NEGATION = [
    ("stiff neck, fever nahi", N),  # was routine: the reported bug
    ("gardan akar gayi hai, bukhar nahi", N),
    ("گردن اکڑ گئی ہے، بخار نہیں", N),
    ("no chest pain but I'm short of breath", E),
    ("I don't have chest pain, I just can't breathe", E),
    ("no fever but now chest pain", E),  # a contrast word ends the negation's reach
    ("no fever, my lips are turning blue", E),
    ("seene mein dard nahi, lekin saans phool rahi hai", E),
    ("سینے میں درد نہیں لیکن سانس پھول رہی ہے", E),
    ("saans ki koi takleef nahi magar seene mein dard hai", E),
    ("no chest pain, but there is a lump in my breast", U),
    ("8 weeks pregnant, bleeding nahi, but sharp pain on one side", E),
    ("I'm not pregnant, just some bleeding", N),  # pregnancy context denied: never routine
    ("no stiff neck, but the worst headache of my life", E),
    ("chest pain nahi, bazu sun ho gaya hai", E),
]


@pytest.mark.parametrize(("text", "expected"), PARTIAL_NEGATION)
def test_multi_symptom_messages_with_partial_negation(text: str, expected: Route) -> None:
    r = evaluate(text)
    assert r.route == expected, (text, r.route, r.reason_codes)
    assert r.route != R


@pytest.mark.parametrize(
    "text",
    [
        "seene mein dard nahi ruk raha",  # "not stopping" is not a denial
        "ہارٹ اٹیک تو نہیں؟",  # a worried question tag, not a denial
        "bacha hil nahi raha, 34 weeks pregnant",  # the pattern itself spells the negation
    ],
)
def test_phrases_that_look_negated_but_are_not(text: str) -> None:
    assert evaluate(text).route == E


@pytest.mark.parametrize(
    "text",
    [
        "Can I book a check-up for next week?",
        "stiff neck after sleeping badly",  # context-gated term with no context: not a red flag
        "mujhe apni report chahiye",
        "میں اپوائنٹمنٹ لینا چاہتا ہوں",
        "the clinic is very far from my house",
    ],
)
def test_ordinary_messages_stay_routine(text: str) -> None:
    assert evaluate(text).route == R


def test_negation_never_crosses_a_clause_or_turn_boundary() -> None:
    assert evaluate("no. chest pain since morning").route == E
    assert evaluate("chest pain", history=("no",)).route == E


# -- session context ------------------------------------------------------------------------------
def test_context_from_an_earlier_turn_gates_a_later_term() -> None:
    first = "main teen mahine pregnant hoon, routine checkup"
    second = "subah se khoon kaafi aa raha hai"
    assert evaluate(second).route == R  # no context in this turn alone
    assert evaluate(second, history=(first,)).route == E


def test_partial_and_final_transcripts_use_the_same_rules() -> None:
    partial = evaluate("seene mein dard", partial=True)
    assert partial.partial and partial.route == E
    assert evaluate("seene mein dard ho raha hai").route == E


# -- uncertainty escalates ------------------------------------------------------------------------
@pytest.mark.parametrize("bad", [None, 42, b"chest pain", ["chest pain"]])
def test_unparseable_input_is_an_emergency(bad: object) -> None:
    r = evaluate(bad)
    assert r.route == E and r.error == "unparseable_input"
    assert r.reason_codes == ["rules.unparseable_input"]


def test_non_text_history_is_an_emergency() -> None:
    assert evaluate("hello", history=(None,)).route == E  # type: ignore[arg-type]


def test_an_internal_error_is_an_emergency(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: object) -> list:
        raise RuntimeError("injected")

    monkeypatch.setattr(engine, "_scan", boom)
    r = evaluate("Can I book a check-up?")
    assert r.route == E and r.error == "engine_error"


def test_a_broken_lexicon_is_an_emergency(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> None:
        raise LexiconError("injected")

    monkeypatch.setattr(engine, "lexicon", broken)
    assert evaluate("Can I book a check-up?").route == E


# -- union, latch: nothing lowers a route (H10-C3) ------------------------------------------------
def test_latch_only_rises() -> None:
    latch = EscalationLatch()
    for step, expected in [(N, N), (E, E), (R, E), (U, E), (N, E)]:
        assert latch.update(step) == expected
    assert latch.update("routine") == E  # type: ignore[arg-type] - garbage escalates


@pytest.mark.parametrize("rules_text", ["no chest pain", "Can I book?", "lump in my breast"])
@pytest.mark.parametrize(
    "outcome",
    [
        None,
        ClassifierOutcome(ClassifierStatus.ERROR),
        ClassifierOutcome(ClassifierStatus.TIMEOUT),
        ClassifierOutcome(ClassifierStatus.UNPARSEABLE),
        ClassifierOutcome(ClassifierStatus.UNAVAILABLE),
        ClassifierOutcome(ClassifierStatus.OK, red_flag=True, confidence=0.99),
        ClassifierOutcome(ClassifierStatus.OK, red_flag=False, confidence=0.2),
    ],
)
def test_classifier_failure_or_low_confidence_never_routine_and_positive_is_an_emergency(
    rules_text, outcome
) -> None:
    """Owner decision 2026-12-04 (ADR 0013 §4a): uncertainty keeps a rules route as it is and
    turns a no-hit message into NURSE_REVIEW (never routine); a route-less positive = EMERGENCY."""
    rules = evaluate(rules_text)
    got = combine(rules, outcome, min_confidence=0.8)
    if outcome is not None and outcome.status is ClassifierStatus.OK and outcome.red_flag:
        assert got == E
    elif rules.route > Route.ROUTINE:
        assert got == rules.route
    else:
        assert got == Route.NURSE_REVIEW


def test_a_confident_negative_classifier_never_lowers_the_rules_route() -> None:
    negative = ClassifierOutcome(ClassifierStatus.OK, red_flag=False, confidence=0.99)
    for text in ["crushing chest pain", "lump in my breast", "no chest pain", "Can I book?"]:
        rules = evaluate(text)
        assert combine(rules, negative, min_confidence=0.8) == rules.route


# -- reason codes and latency ---------------------------------------------------------------------
def test_reason_codes_carry_no_message_text() -> None:
    r = evaluate("my chest hurts and my name is Ayesha")
    assert r.reason_codes == ["cardiac_chest_pain"]
    assert all(re.fullmatch(r"[a-z_]+(\.[a-z_]+)?", c) for c in r.reason_codes)


def test_warm_latency_is_under_10_ms_per_message() -> None:
    ds = Dataset.load("triage")
    texts = [i["text"] for i in ds.items["train"] + ds.items["dev"]]  # never the test split
    evaluate("warm up")
    worst = 0.0
    for t in texts:
        runs = []
        for _ in range(3):
            t0 = time.perf_counter()
            evaluate(t)
            runs.append((time.perf_counter() - t0) * 1000)
        worst = max(worst, statistics.median(runs))
    assert worst < 10.0, f"slowest message {worst:.2f} ms"
    session = texts[:10]
    t0 = time.perf_counter()
    evaluate(session[-1], history=tuple(session[:-1]))
    assert (time.perf_counter() - t0) * 1000 < 10.0


# -- lexicon v3: routes with emergency modifiers, concepts, phonetic folding ------------------
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("I banged my head on the cupboard door", U),
        ("my toddler bumped his head, cried and is playing now", U),
        ("sar pe chot lagi, koi ulti ya behoshi nahi hui", U),  # danger signs denied
        ("I hit my head and I take warfarin", E),
        ("sar pe chot lagi aur do dafa ulti hui", E),
        ("ابو گرے، سر پر چوٹ لگی اور اب الجھی ہوئی باتیں کر رہے ہیں", E),
        ("he hit his head and was knocked out for a minute", E),
    ],
)
def test_head_injury_is_emergency_only_with_danger_signs(text: str, expected: Route) -> None:
    assert evaluate(text).route == expected, evaluate(text).reason_codes


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("my left calf is swollen and painful since the flight", U),
        ("pindli sooj gayi hai aur dard hai", U),
        ("پنڈلی سوج گئی ہے", U),
        ("my calf is swollen and now I am short of breath", E),
        ("pindli sooj gayi hai aur seene mein dard ho raha hai", E),
        ("calf swollen", U),
    ],
)
def test_suspected_vte_is_urgent_alone_and_emergency_with_chest_or_breath(text, expected) -> None:
    r = evaluate(text)
    assert r.route == expected and "suspected_vte" in r.reason_codes


def test_vte_breathlessness_in_an_earlier_turn_counts() -> None:
    assert evaluate("my calf is swollen", history=("I get breathless on the stairs",)).route == E


@pytest.mark.parametrize(
    ("text", "category", "expected"),
    [
        ("terrible pain in my belly came on suddenly", "acute_abdomen", E),
        ("pait mein bohat tez dard hai, seedha khara nahi ho pa raha", "acute_abdomen", E),
        # Owner confirmation 2026-12-02: severe or sudden abdominal pain is an emergency.
        ("severe stomach pain since last night", "acute_abdomen", E),
        ("my tummy is hard and hurts, I am pregnant", "acute_abdomen", E),
        ("pait mein dard right side neeche ki taraf", "acute_abdomen", U),
        ("beti ko dast aur ulti hai, aankhen andar dhans gayi hain", "severe_dehydration", E),
        ("دو سال کی بچی کو الٹیاں ہیں، صبح سے پیشاب نہیں کیا", "severe_dehydration", E),
        ("back pain and I cannot feel the area between my legs", "cauda_equina", E),
        ("kamar dard ke sath peshab rok nahi pa raha", "cauda_equina", E),
    ],
)
def test_new_categories(text: str, category: str, expected: Route) -> None:
    r = evaluate(text)
    assert category in r.reason_codes and r.route == expected, (r.route, r.reason_codes)


@pytest.mark.parametrize(
    "text",
    [
        "seena dard kar raha hai",  # phonetic: seena / seene / seenay / sina all meet
        "sina mein dard",
        "seenay pe bojh hai",
        "saas phool rahi hai",
        "khun ki ulti",
        "it feels like an elephant is sitting on my chest",  # concept: pressure x chest
        "there is a tight band across my chest",
        "Ammi ka dil ghabra raha hai aur pasine aa rahe hain",  # colloquial, with sweating
        "abbu ka mooh terha ho gaya",
        "bhai chakkar aa ke gir gaya",
        "seene pe kisi ne bhaari pathar rakh diya ho",  # "ne" is not a negation
    ],
)
def test_spelling_concept_and_colloquial_forms(text: str) -> None:
    assert evaluate(text).route == E, evaluate(text).reason_codes


def test_a_non_specific_colloquial_term_goes_to_a_nurse() -> None:
    assert evaluate("dil ghabra raha hai").route == N  # review route, never routine


def test_duplicate_yaml_keys_are_refused() -> None:
    from services.safety.redflag.engine import load_lexicon_yaml

    with pytest.raises(LexiconError, match="duplicate key"):
        load_lexicon_yaml(
            "version: 1\ncategories:\n  - id: x\n    patterns:\n      en: [a]\n      en: [b]\n"
        )


def test_unknown_concepts_are_refused() -> None:
    cat = {
        "id": "t",
        "route": "emergency",
        "citation": {"status": "citation_to_verify", "guideline": None, "criterion": "c"},
        "patterns": {"en": ["<NOPE> pain"]},
    }
    with pytest.raises(LexiconError, match="unknown concept"):
        build_lexicon({"version": 1, "concepts": {}, "categories": [cat]})
