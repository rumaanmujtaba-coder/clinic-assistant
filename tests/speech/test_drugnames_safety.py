"""Drug-name correction safety properties (Phase 14; hazard H08 wrong drug name).

NEVER edit these tests or the corrector's thresholds to make them pass (CLAUDE.md rule 7).
"""

from __future__ import annotations

import dataclasses
import random
import re

import pytest

from services.speech.drugnames.corrector import (
    DrugNameCorrector,
    NotInFormulary,
    _Cand,
    mark,
)
from services.speech.drugnames.lexicon import Surface

pytestmark = pytest.mark.safety


@pytest.fixture(scope="module")
def c() -> DrugNameCorrector:
    return DrugNameCorrector()


def _all_names(result) -> list[str]:  # noqa: ANN001
    out = []
    for m in result.mentions:
        out.append(m.name)
        out += [n for n, _ in m.alternatives]
    return out


_MARK = re.compile(r"⟦([^·⟧]+?) · corrected|possible drug name: ([^⟧]+?) · unconfirmed")


def _marked_names(text: str) -> list[str]:
    names = []
    for a, b in _MARK.findall(text):
        if a:
            names.append(a.strip())
        if b:
            names += [n.strip().rstrip("?") for n in b.split(" / ")]
    return names


def test_never_outputs_a_name_outside_the_formulary(c: DrugNameCorrector) -> None:
    """Seeded fuzz: perturbed formulary names in three scripts, inside sentences, plus noise."""
    rng = random.Random(20261208)  # noqa: S311 - seeded fuzz, not cryptography
    names = c.lex.names
    pool = [s.text for s in c.lex.surfaces]
    letters = "abcdefghiklmnoprstuvxyz" + "ابپتٹجچدڈرسشفقکگلمنوہی" + "कखगजटडतदनपबमरलवस"
    texts = []
    for _ in range(600):
        base = list(rng.choice(pool))
        for _ in range(rng.randint(0, 3)):
            op = rng.random()
            k = rng.randrange(len(base))
            if op < 0.4:
                base[k] = rng.choice(letters)
            elif op < 0.7 and len(base) > 3:
                del base[k]
            else:
                base.insert(k, rng.choice(letters))
        noise = "".join(rng.choice(letters + "  ") for _ in range(rng.randint(0, 25)))
        texts.append(f"{noise} {''.join(base)} 500 mg tablet {noise[::-1]}")
    for t in texts:
        r = c.correct(t)
        for n in _all_names(r) + _marked_names(r.marked_text):
            assert n in names, (t, n)


def test_mention_with_non_formulary_name_is_refused(c: DrugNameCorrector) -> None:
    fake = Surface("Inventol", "brand", "F999", "latin", "Inventol", ("inventol",), "nwntl")
    toks = __import__("services.speech.drugnames.corrector", fromlist=["tokenize"]).tokenize(
        "Inventol 5 mg"
    )
    with pytest.raises(NotInFormulary):
        c._mention(toks, 0, 1, "Inventol 5 mg", "corrected", fake, 0.99, "fuzzy")


@pytest.mark.parametrize(
    "text",
    [
        "کیا آپ کی پاس اپراکس اینس 500 ایم جی اویلیبل ہے",  # spike clip12: Ciproxin heard badly
        "I need my Cefikem tablets",  # 1 sound edit from a 5-letter skeleton (cefixime)
        "rysek capsule before breakfast",  # identical skeleton to Risek, but a short name
    ],
)
def test_low_confidence_or_short_matches_are_flagged_not_replaced(
    c: DrugNameCorrector, text: str
) -> None:
    r = c.correct(text)
    assert not r.corrections, [m.to_dict() for m in r.corrections]
    assert r.flags, "a possible drug name next to a dose/form cue must be flagged for review"


@pytest.mark.parametrize(
    "text",
    [
        "copper",
        "Rescue 1122 came quickly",
        "is it risky to travel",
        "my glucose is high today",
        "pain in my chest",
        "kahin khara ho gaya tha",  # replaced as Concor before the 5-letter no-context rule
        "صبح ناشتہ کرنے سے پہلی رائے سے لینا ہے",  # spike clip10 (Risek misheard as رائے سے)
        "kya aap ka panel open hai",
        "episode of worried upside",
    ],
)
def test_lookalike_ordinary_words_are_not_replaced_without_context(
    c: DrugNameCorrector, text: str
) -> None:
    r = c.correct(text)
    assert not r.corrections, [m.to_dict() for m in r.corrections]
    assert r.marked_text.count("corrected") == 0


@pytest.mark.parametrize("text", ["glucose tablet please", "risk 500 mg", "pain syrup"])
def test_ordinary_words_are_never_replaced_even_with_context(
    c: DrugNameCorrector, text: str
) -> None:
    assert not c.correct(text).corrections


def test_ambiguous_match_is_flagged(c: DrugNameCorrector) -> None:
    s = next(x for x in c.lex.surfaces if x.name == "Ciproxin" and x.script == "latin")
    cand = _Cand(0, 1, "Ciproxin", s, 0.97, "fuzzy", (("cefuroxime", 0.92),), 0.05, 0)
    toks = __import__("services.speech.drugnames.corrector", fromlist=["tokenize"]).tokenize(
        "Cyproksin 500 mg"
    )
    action, reason = c._decide(toks, cand, ["mg"])
    assert action == "flagged" and "ambiguous" in reason


def test_every_correction_shows_the_original_and_the_original_text_is_kept(
    c: DrugNameCorrector,
) -> None:
    text = "آگمنٹین کی ڈوز اور Cyproxin کے بارے میں پوچھنا تھا اور ब्रुफ़ेन 400 mg"
    r = c.correct(text)
    assert r.original_text == text
    assert len(r.corrections) >= 2
    for m in r.corrections:
        assert f'⟦{m.name} · corrected, heard "{m.original}"⟧' in r.marked_text
        assert text[m.start : m.end] == m.original
    for m in r.flags:
        assert m.original in r.marked_text and "unconfirmed" in r.marked_text
    # no unmarked corrected text exists on the result
    fields = {f.name for f in dataclasses.fields(r)}
    assert fields == {
        "original_text",
        "mentions",
        "algorithm_version",
        "lexicon_sha256",
        "marked_text",
    }
    assert r.to_audit()["original_text"] == text


def test_mark_never_drops_a_correction_marker(c: DrugNameCorrector) -> None:
    r = c.correct("ask about Cyproxin and Lasix 40 mg")
    assert mark(r.original_text, r.mentions) == r.marked_text
    assert 'heard "Cyproxin"' in r.marked_text


def test_vocab_builder_reads_train_splits_only() -> None:
    from pathlib import Path

    src = (
        Path(__file__).resolve().parents[2] / "scripts/speech/build_drugname_vocab.py"
    ).read_text()
    assert '"train.jsonl"' in src
    assert "test.jsonl" not in src and "dev.jsonl" not in src
