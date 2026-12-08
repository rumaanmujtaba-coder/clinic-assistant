"""Post-ASR drug-name correction against the formulary (Phase 14; draft ADR; hazard H08).

Input: one transcript (Urdu script, Latin, Devanagari or a mix). Output: a `CorrectionResult`
with every drug mention found, each one:

- `matched`   the formulary name is already written exactly in Latin: the text is unchanged;
- `corrected` an Urdu-script formulary spelling, or a confident fuzzy match: the text shows
              the formulary name **marked as corrected, with what was heard**;
- `flagged`   a possible drug name below the replacement bar: the text is unchanged and a
              "possible drug name: X?" marker is added for human review.

Safety properties (tested in tests/speech/test_drugnames_safety.py, marked `safety`):

1. Every name the corrector outputs is a formulary name (`Lexicon.names`); this is checked
   again when a mention is built (`NotInFormulary`).
2. Fuzzy matches below `REPLACE_MIN` similarity, more than `strict_edits_allowed` plain
   skeleton edits away (0 below 6 letters, 1 from 6), ambiguous ones (a second formulary entry
   within `MARGIN_MIN`), short names (skeleton < `MIN_SKEL_REPLACE` letters) and spans made
   only of common words are never replaced: at most flagged.
3. A fuzzy match is replaced only with a dose/form/medicine cue nearby, or when it is a
   near-exact (≥ `NO_CONTEXT_REPLACE_MIN`) misspelling of a long name.
4. There is no unmarked corrected text: `marked_text` always shows the original next to each
   correction. The original transcript is kept unchanged in `original_text`.

Pure function of (text, formulary file): no model, no network, no state, no logging of text.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field

from services.safety.normalise import fold
from services.speech.drugnames.lexicon import Lexicon, Surface, load_lexicon
from services.speech.drugnames.phonetic import (
    CLASS_OF,
    edit_distance,
    phrase_skeleton,
    similarity,
    strict_edits_allowed,
)
from services.speech.drugnames.vocab import COMMON_WORDS, CONTEXT_CUES, CONTEXT_PHRASES

ALGORITHM_VERSION = "drugnames-v1"

# Thresholds (draft ADR §3). Tuned on DEV only (spike clips + dev scripts, simulated variants).
REPLACE_MIN = 0.85  # fuzzy similarity needed to replace (with a context cue)
NO_CONTEXT_REPLACE_MIN = 0.95  # ... without a context cue (long names only)
NO_CONTEXT_MIN_SKEL = 5  # a no-context replacement needs a skeleton this long
MARGIN_MIN = 0.10  # best entry must beat any other formulary entry by this much
MIN_SKEL_REPLACE = 4  # shorter formulary skeletons are never fuzzy-replaced
MIN_SKEL_FLAG = 3  # shorter spans are never considered at all
FLAG_MIN_CONTEXT = 0.67  # flag with a context cue nearby
FLAG_MIN_NO_CONTEXT = 0.85  # flag without a cue (not for common words)
# Latin-script spans: ASR writes Latin drug names nearly right or not at all, and most Latin
# words are ordinary English / Roman Urdu, so the flag bar is higher there.
FLAG_MIN_CONTEXT_LATIN = 0.80
FLAG_MIN_NO_CONTEXT_LATIN = 0.90
CONTEXT_WINDOW = 3  # tokens either side
MAX_FUZZY_TOKENS = 3  # ASR splits names into up to 3 words ("رائے سے", "glu co phage")
MAX_ALTERNATIVES = 3
ONSET_PENALTY = 0.10  # first consonant in a different sound class


class NotInFormulary(AssertionError):
    """A name not in the formulary reached a mention: a bug, never shown."""


@dataclass(frozen=True)
class Token:
    text: str
    start: int
    end: int
    key: str  # folded form for exact / vocabulary lookup


@dataclass(frozen=True)
class DrugMention:
    start: int  # character offsets of the heard span in `original_text`
    end: int
    original: str  # the heard span, verbatim
    action: str  # "matched" | "corrected" | "flagged"
    name: str  # formulary Latin name (for "flagged": the top suggestion)
    formulary_ids: tuple[str, ...]
    kind: str  # "generic" | "brand"
    confidence: float  # 0..1 similarity of the heard span to `name`
    method: str  # "exact_latin" | "exact_urdu" | "fuzzy"
    context_cues: tuple[str, ...] = ()
    alternatives: tuple[tuple[str, float], ...] = ()  # other formulary names considered
    reason: str = ""  # why it was flagged rather than replaced

    def to_dict(self) -> dict:
        return {
            "start": self.start,
            "end": self.end,
            "original": self.original,
            "action": self.action,
            "name": self.name,
            "formulary_ids": list(self.formulary_ids),
            "kind": self.kind,
            "confidence": round(self.confidence, 3),
            "method": self.method,
            "context_cues": list(self.context_cues),
            "alternatives": [[n, round(c, 3)] for n, c in self.alternatives],
            "reason": self.reason,
        }


@dataclass(frozen=True)
class CorrectionResult:
    original_text: str
    mentions: tuple[DrugMention, ...]
    algorithm_version: str = ALGORITHM_VERSION
    lexicon_sha256: str = ""
    marked_text: str = field(default="")  # see `mark()`

    @property
    def corrections(self) -> tuple[DrugMention, ...]:
        return tuple(m for m in self.mentions if m.action == "corrected")

    @property
    def flags(self) -> tuple[DrugMention, ...]:
        return tuple(m for m in self.mentions if m.action == "flagged")

    def to_audit(self) -> dict:
        """Audit payload (rule 4): spans, originals, versions. The caller adds ASR model id,
        transcript id and timestamps; this module never writes the audit log itself."""
        return {
            "algorithm_version": self.algorithm_version,
            "lexicon_sha256": self.lexicon_sha256,
            "original_text": self.original_text,
            "marked_text": self.marked_text,
            "mentions": [m.to_dict() for m in self.mentions],
        }


def mark(text: str, mentions: Sequence[DrugMention]) -> str:
    """The only text form the corrector produces: originals always visible.

    corrected -> `⟦Ciproxin · corrected, heard "Cyproxin"⟧`
    flagged   -> `Cyproxin ⟦possible drug name: Ciproxin? · unconfirmed⟧`
    matched   -> unchanged."""
    out, pos = [], 0
    for m in sorted(mentions, key=lambda m: m.start):
        out.append(text[pos : m.start])
        if m.action == "corrected":
            out.append(f'⟦{m.name} · corrected, heard "{m.original}"⟧')
        elif m.action == "flagged":
            alts = "".join(f" / {n}?" for n, _ in m.alternatives[:2])
            out.append(f"{m.original} ⟦possible drug name: {m.name}?{alts} · unconfirmed⟧")
        else:
            out.append(m.original)
        pos = m.end
    out.append(text[pos:])
    return "".join(out)


def tokenize(text: str) -> list[Token]:
    """Words = runs of letters, marks and digits (any script), with character offsets."""
    toks: list[Token] = []
    start = None
    for i, ch in enumerate(text + " "):
        word_char = unicodedata.category(ch)[0] in "LMN" if i < len(text) else False
        if word_char and start is None:
            start = i
        elif not word_char and start is not None:
            w = text[start:i]
            toks.append(Token(w, start, i, fold(w)))
            start = None
    return toks


@dataclass(frozen=True)
class _Cand:
    i: int
    j: int  # tokens [i, j)
    name: str
    surface: Surface
    sim: float
    method: str
    alternatives: tuple[tuple[str, float], ...]
    margin: float
    strict_edits: int


class DrugNameCorrector:
    def __init__(self, lexicon: Lexicon | None = None) -> None:
        self.lex = lexicon or load_lexicon()
        self._names = self.lex.names
        self._exact: dict[tuple[str, ...], list[Surface]] = {}
        for s in self.lex.surfaces:
            self._exact.setdefault(s.words, []).append(s)
        self._max_exact = max(len(k) for k in self._exact)
        self._fuzzy = [s for s in self.lex.surfaces if len(s.skel) >= MIN_SKEL_FLAG]

    # ---- public ---------------------------------------------------------------------------

    def correct(self, text: str) -> CorrectionResult:
        toks = tokenize(text)
        used = [False] * len(toks)
        mentions: list[DrugMention] = []
        # 1. exact formulary spellings (longest first)
        for n in range(self._max_exact, 0, -1):
            for i in range(len(toks) - n + 1):
                if any(used[i : i + n]):
                    continue
                key = tuple(t.key for t in toks[i : i + n])
                hits = self._exact.get(key)
                if not hits:
                    continue
                s = hits[0]
                if s.script == "urdu" and self._all_common(toks[i : i + n]):
                    continue
                for k in range(i, i + n):
                    used[k] = True
                action = "matched" if s.script == "latin" else "corrected"
                mentions.append(
                    self._mention(toks, i, i + n, text, action, s, 1.0, f"exact_{s.script}")
                )
        exact_spans = [(m.start, m.end) for m in mentions]
        # 2. fuzzy candidates over the remaining tokens
        cands = [c for c in self._fuzzy_cands(toks, used)]
        cands.sort(key=lambda c: (-c.sim, c.j - c.i))
        for c in cands:
            if any(used[c.i : c.j]):
                continue
            cues = self._cues(toks, c.i, c.j, exact_spans)
            decision = self._decide(toks, c, cues)
            if decision is None:
                continue
            action, reason = decision
            for k in range(c.i, c.j):
                used[k] = True
            mentions.append(
                self._mention(toks, c.i, c.j, text, action, c.surface, c.sim, c.method,
                              cues, c.alternatives, reason)
            )  # fmt: skip
        mentions.sort(key=lambda m: m.start)
        return CorrectionResult(
            original_text=text,
            mentions=tuple(mentions),
            lexicon_sha256=self.lex.sha256,
            marked_text=mark(text, mentions),
        )

    # ---- internals ------------------------------------------------------------------------

    def _mention(self, toks, i, j, text, action, s, conf, method, cues=(), alts=(), reason=""):  # noqa: ANN001, ANN202, PLR0913
        if s.name not in self._names:  # defence in depth: never a non-formulary name
            raise NotInFormulary(s.name)
        for n, _ in alts:
            if n not in self._names:
                raise NotInFormulary(n)
        start, end = toks[i].start, toks[j - 1].end
        return DrugMention(
            start=start,
            end=end,
            original=text[start:end],
            action=action,
            name=s.name,
            formulary_ids=self.lex.ids_for(s.name),
            kind=s.kind,
            confidence=conf,
            method=method,
            context_cues=tuple(cues),
            alternatives=tuple(alts),
            reason=reason,
        )

    @staticmethod
    def _all_common(toks: Sequence[Token]) -> bool:
        return all(t.key in COMMON_WORDS for t in toks)

    @staticmethod
    def _is_skippable(t: Token) -> bool:
        return t.key in CONTEXT_CUES or any(ch.isdigit() for ch in t.text)

    def _fuzzy_cands(self, toks: list[Token], used: list[bool]) -> list[_Cand]:
        out: list[_Cand] = []
        for n in range(1, MAX_FUZZY_TOKENS + 1):
            for i in range(len(toks) - n + 1):
                span = toks[i : i + n]
                if any(used[i : i + n]) or any(self._is_skippable(t) for t in span):
                    continue
                if n > 1 and any(t.key in COMMON_WORDS for t in span):
                    continue  # a multi-word span may not contain an ordinary word
                skel = phrase_skeleton([t.text for t in span])
                if len(skel) < MIN_SKEL_FLAG:
                    continue
                best: dict[str, tuple[float, Surface]] = {}
                for s in self._fuzzy:
                    if abs(len(s.skel) - len(skel)) > 3:
                        continue
                    sim = similarity(skel, s.skel)
                    if CLASS_OF.get(skel[0], skel[0]) != CLASS_OF.get(s.skel[0], s.skel[0]):
                        sim -= ONSET_PENALTY  # ASR rarely changes the first sound class
                    if sim >= FLAG_MIN_CONTEXT and sim > best.get(s.name, (0.0, s))[0]:
                        best[s.name] = (sim, s)
                if not best:
                    continue
                ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], kv[0]))
                top_name, (top_sim, top_s) = ranked[0]
                top_ids = set(self.lex.ids_for(top_name))
                others = [
                    (n2, s2)
                    for n2, (s2, _) in ranked[1:]
                    if not top_ids & set(self.lex.ids_for(n2))
                ]
                margin = top_sim - (others[0][1] if others else 0.0)
                alts = tuple(others[:MAX_ALTERNATIVES])
                edits = edit_distance(skel, top_s.skel)
                out.append(_Cand(i, i + n, top_name, top_s, top_sim, "fuzzy", alts, margin, edits))
        return out

    def _cues(self, toks, i, j, exact_spans) -> list[str]:  # noqa: ANN001
        lo, hi = max(0, i - CONTEXT_WINDOW), min(len(toks), j + CONTEXT_WINDOW)
        cues: list[str] = []
        for k in range(lo, hi):
            if i <= k < j:
                continue
            t = toks[k]
            if t.key in CONTEXT_CUES:
                cues.append(t.text)
            if k + 1 < hi and (t.key, toks[k + 1].key) in CONTEXT_PHRASES:
                cues.append(f"{t.text} {toks[k + 1].text}")
        for s, e in exact_spans:  # another drug name right next to it
            if toks[lo].start <= s and e <= toks[hi - 1].end:
                cues.append("drug-name nearby")
        return cues

    def _decide(self, toks, c: _Cand, cues: list[str]) -> tuple[str, str] | None:  # noqa: ANN001
        span = toks[c.i : c.j]
        common = self._all_common(span)
        has_cue = bool(cues)
        # flag eligibility first: anything below it is ignored
        if common and not has_cue:
            return None
        if len(c.surface.skel) < MIN_SKEL_REPLACE and not has_cue:
            return None  # short names ("Risek", "Keppra") collide with ordinary words
        latin = all(t.text.isascii() for t in span)
        if latin:
            bar = FLAG_MIN_CONTEXT_LATIN if has_cue else FLAG_MIN_NO_CONTEXT_LATIN
        else:
            bar = FLAG_MIN_CONTEXT if has_cue else FLAG_MIN_NO_CONTEXT
        if c.sim < bar:
            return None
        reasons = []
        if common:
            reasons.append("ordinary word")
        if c.sim < REPLACE_MIN:
            reasons.append("low similarity")
        if c.margin < MARGIN_MIN:
            reasons.append("ambiguous: another formulary name is close")
        if c.strict_edits > strict_edits_allowed(c.surface.skel):
            reasons.append(f"{c.strict_edits} sound edit(s) from the formulary spelling")
        if len(c.surface.skel) < MIN_SKEL_REPLACE:
            reasons.append("short name")
        if not has_cue and (
            c.sim < NO_CONTEXT_REPLACE_MIN or len(c.surface.skel) < NO_CONTEXT_MIN_SKEL
        ):
            reasons.append("no dose/medicine context")
        if reasons:
            return "flagged", "; ".join(reasons)
        return "corrected", ""


_DEFAULT: DrugNameCorrector | None = None


def correct(text: str) -> CorrectionResult:
    """Module-level convenience: one shared corrector built from the formulary file."""
    global _DEFAULT  # noqa: PLW0603
    if _DEFAULT is None:
        _DEFAULT = DrugNameCorrector()
    return _DEFAULT.correct(text)
