"""Deterministic urgency of a structured intake answer (T-a, owner decision 2026-12-24, ADR 0040).

An intake button answer ("1", "2" or the option's own word) is a closed code, not free text. It
used to be shown to the red-flag classifier as its bare option text ("It started today."), and
the model raised EMERGENCY on it (owner triage test 2026-12-24 17:33). Now these rules judge it,
together with the complaint and the answers before it. They can only RAISE: ROUTINE here means
"this answer adds nothing", never "not urgent". The red-flag rules still run on every answer as
sent, guard B still sees the option text, and ALL free text still goes to the classifier
(CLAUDE.md rule 2 unchanged; the escalation latch only rises).

Rules (citations as in the lexicon: titles only, not clinically validated, ADR 0005). The
complaint is matched with the red-flag lexicon's own concepts (EN, Roman Urdu, Urdu script). A
denied term ("no headache") still counts: the error is on the raising side.

| reason code                     | condition                                    | route     |
|---------------------------------|----------------------------------------------|-----------|
| intake.sudden_severe_headache   | headache, severe, started today              | EMERGENCY |
| intake.severe_headache_pregnant | headache, severe, pregnant                   | EMERGENCY |
| intake.severe_chest_pain        | chest pain or pressure, severe               | EMERGENCY |
| intake.severe_breathing         | trouble breathing, severe                    | EMERGENCY |
| intake.severe_abdominal_pregnant| abdominal pain, severe, pregnant             | EMERGENCY |
| intake.severe_today             | severe, started today (as triage-proposal-v1)| URGENT    |
| intake.severe_pregnant          | severe, pregnant (as triage-proposal-v1)     | URGENT    |

Both levels are raised live. EMERGENCY: the emergency advice. URGENT (owner decision 2026-12-28):
the urgent notice, the same-day offer and a staff alert, so no "severe, started today" patient is
left without a notice; the intake goes on (ADR 0040 §7).

Pure: no I/O, no model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache

from services.safety.normalise import normalise
from services.safety.redflag.engine import (
    LEXICON_PATH,
    Route,
    compile_pattern,
    expand_concepts,
    load_lexicon_yaml,
)

URGENCY_VERSION = "intake-urgency-v1"
_PATTERNS = {
    "headache": ("<HEADACHE>", "(sar|sir|head|سر) .. <PAIN>", "migraine"),
    "chest": ("<CHEST> .. (<PAIN>|<PRESSURE>)", "(<PAIN>|<PRESSURE>) .. <CHEST>"),
    "breath": ("<BREATH> .. <BREATH_BAD>", "<BREATH_BAD> .. <BREATH>", "breathless\\w*",
               "short\\w* of breath"),
    "abdomen": ("<ABDOMEN> .. <PAIN>", "<PAIN> .. <ABDOMEN>", "stomachache"),
}  # fmt: skip


@dataclass(frozen=True)
class AnswerUrgency:
    route: Route
    reasons: tuple[str, ...]


@cache
def _compiled() -> dict[str, tuple[re.Pattern[str], ...]]:
    concepts = load_lexicon_yaml(LEXICON_PATH.read_text(encoding="utf-8")).get("concepts") or {}
    return {k: tuple(compile_pattern(expand_concepts(p, concepts)) for p in ps)
            for k, ps in _PATTERNS.items()}  # fmt: skip


def complaint_concepts(complaint: str | None) -> frozenset[str]:
    norm = normalise(complaint or "")
    return frozenset(k for k, ps in _compiled().items() if any(p.search(norm) for p in ps))


def _judge(about: frozenset[str], answers: dict[str, str | None]) -> dict[str, Route]:
    severe = answers.get("severity") == "severe"
    today = answers.get("onset") == "today"
    pregnant = answers.get("history") == "pregnant"
    checks = (
        ("intake.sudden_severe_headache", "headache" in about and today, Route.EMERGENCY),
        ("intake.severe_headache_pregnant", "headache" in about and pregnant, Route.EMERGENCY),
        ("intake.severe_chest_pain", "chest" in about, Route.EMERGENCY),
        ("intake.severe_breathing", "breath" in about, Route.EMERGENCY),
        ("intake.severe_abdominal_pregnant", "abdomen" in about and pregnant, Route.EMERGENCY),
        ("intake.severe_today", today, Route.URGENT_REVIEW),
        ("intake.severe_pregnant", pregnant, Route.URGENT_REVIEW),
    )  # every rule needs "severe"
    return {code: route for code, hit, route in checks if severe and hit}


def judge_answer(complaint: str | None, answers: dict[str, str | None], question: str,
                 code: str | None) -> AnswerUrgency:  # fmt: skip
    """What THIS answer adds, given the complaint and the answers before it. A reason that
    already held before this answer is not raised again (it was raised on its own turn)."""
    about = complaint_concepts(complaint)
    before = _judge(about, {k: v for k, v in answers.items() if k != question})
    now = _judge(about, {**answers, question: code})
    new = {c: r for c, r in now.items() if c not in before}
    top = max(new.values(), default=Route.ROUTINE)
    return AnswerUrgency(top, tuple(sorted(c for c, r in new.items() if r == top)))
