"""Safety tests for H20: Urdu in Devanagari script bypasses the deterministic checks.

ASR can emit Urdu speech in Devanagari, and Kokoro's Urdu voice reads Devanagari (UR TTS forms).
Until 2026-12-04 the normaliser stripped Devanagari vowel signs, so no red-flag rule and no
outbound detector could match Devanagari text (ADR 0018 §8.4, §9).

See docs/safety/hazard-log.md. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import json

import pytest

pytestmark = pytest.mark.safety


def test_h20_c1_normaliser_keeps_devanagari_and_strips_arabic_diacritics() -> None:
    """H20-C1: only Arabic-script diacritics are stripped; Devanagari vowel signs, virama and
    nukta stay part of the word."""
    from services.safety.normalise import normalise

    assert normalise("दिन में दो बार") == "दिन में दो बार"
    assert normalise("दर्द") == "दर्द"  # virama kept
    assert normalise("ज़रूरत") == normalise("ज़रूरत")  # nukta, precomposed or not
    assert normalise("دَرْد") == "درد"  # harakat still stripped
    assert normalise("बार। फिर") == "बार | फिर"  # danda is a clause boundary


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("दिन में दो बार", "content.dose"),  # Roman + Devanagari frequency pattern
        ("दो गोली", "content.dose"),
        ("मेटफ़ॉर्मिन", "content.drug_name"),  # formulary generic, transliterated
        ("पैनाडोल ले लें", "content.drug_name"),  # formulary brand, consonant skeleton
        ("आपको शायद इन्फ़ेक्शन है", "content.diagnosis"),
        ("यह दिल का दौरा हो सकता है", "content.diagnosis"),
        ("दवा खाएँ", "content.prescription"),
    ],
)
def test_h20_c1_outbound_detectors_read_devanagari(text: str, code: str) -> None:
    """H20-C1: dose, formulary drug, diagnostic-language and prescription checks see
    Devanagari, as written and through Roman Urdu transliteration."""
    from services.safety import detectors

    assert code in {f.code for f in detectors.scan(text)}


def test_h20_c1_override_checker_not_blind_to_devanagari() -> None:
    """H20-C1: every script's positive controls are caught, so UR TTS forms are really checked
    (the override no longer fails them with `checker.blind_to_script`)."""
    from services.approval_tool.override import blind_scripts

    assert blind_scripts() == set()


@pytest.mark.parametrize(
    ("text", "route"),
    [
        ("सीने में दर्द", "EMERGENCY"),
        ("मुझे सांस नहीं आ रही", "EMERGENCY"),
        ("मुँह टेढ़ा हो गया है और बाज़ू कमज़ोर", "EMERGENCY"),
        ("सर में अचानक बहुत तेज़ दर्द", "EMERGENCY"),
        ("सीने में दर्द नहीं है", "NURSE_REVIEW"),  # denied term: nurse review, never routine
        ("chest mein दर्द", "EMERGENCY"),  # mixed scripts
    ],
)
def test_h20_c2_redflag_rules_read_devanagari(text: str, route: str) -> None:
    """H20-C2: the red-flag lexicon runs on Devanagari through Roman Urdu transliteration."""
    from services.safety.redflag.engine import evaluate

    assert evaluate(text).route.name == route


def test_h20_c2_devanagari_context_in_session_history() -> None:
    """H20-C2: a Devanagari turn in the session history still gates a later term."""
    from services.safety.redflag.engine import evaluate

    assert evaluate("ख़ून आ रहा है", history=("मैं उम्मीद से हूँ",)).route.name == "EMERGENCY"
    assert evaluate("ख़ून आ रहा है").route.name == "ROUTINE"  # the context is what gates it


def test_h20_c3_non_devanagari_behaviour_unchanged() -> None:
    """H20-C3: for every train/dev item, test literal and catalog form WITHOUT Devanagari, the
    deterministic safety outputs (fold, normalise, language, detector codes, red-flag route and
    hits, call sessions with history, lexicon/detector/formulary patterns) are identical to the
    code before the change (golden from commit 1c8c779)."""
    from scripts.safety.normalise_golden import GOLDEN, build, compare

    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert len(golden["texts"]) > 7000 and len(golden["sessions"]) > 40
    assert compare(golden, build()) == []
