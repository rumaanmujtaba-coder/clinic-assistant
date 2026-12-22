"""Deterministic red-flag rules engine (CLAUDE.md rule 2; H01-C1, H10-C3; ADR 0013).

`evaluate(text)` runs the lexicon over one message or one (partial or final) voice transcript
and returns a route. Every lexicon category declares its route (ADR 0013 §2, owner decision
2026-12-02):

- EMERGENCY: a live (not denied) hit in an `emergency` category. Emergency template + 1122/115.
- URGENT_REVIEW: a live hit only in `urgent` categories (e.g. suspected-cancer signs): same-day
  clinician review. Never the emergency message, never routine.
- NURSE_REVIEW: every hit is denied: the term itself is negated by an ADJACENT negation ("no chest
  pain", "seene mein dard nahi"), or a context-gated term appears with its context denied
  ("stiff neck, fever nahi"). A message that contains a red-flag term never routes to routine.
- ROUTINE: no red-flag term at all.

Negation scopes only to its adjacent term: it never suppresses another red-flag term in the same
message ("no fever or chest pain" -> chest pain is live -> EMERGENCY).

Uncertainty escalates: input that is not text, or any internal error, returns EMERGENCY.

Nothing here can lower an escalation. `EscalationLatch` keeps the highest route seen in a session
(partial transcripts included), and `combine()` (the union with the model classifier, used from
Phase 5 part 2) can only raise the rules route.

Pure Python, no I/O after import, no model, no network. Target < 10 ms per message.
"""

from __future__ import annotations

import enum
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import yaml

from services.safety.normalise import fold, normalise
from services.safety.translit import has_devanagari, to_roman

LEXICON_PATH = Path(__file__).with_name("lexicon.yaml")
CITATION_STATUSES = ("guideline_named", "citation_to_verify")
CATEGORY_ROUTES = ("emergency", "urgent", "review")
LANG_KEYS = ("en", "roman_ur", "ur", "asr")

# " .. " in a pattern: up to 4 other words in between, never across a clause boundary ("|").
# Lazy, so a match ends at the FIRST anchor word and never stretches over a neighbouring term's
# negation (adjacency, ADR 0013 §3).
_GAP = r"(?: [^ |]+){0,4}? "
_UPPER_ESCAPE = re.compile(r"\\[A-Z]|\\b")


class Route(enum.IntEnum):
    """Ordered: a higher route always wins (union / latch)."""

    ROUTINE = 0
    NURSE_REVIEW = 1
    URGENT_REVIEW = 2
    EMERGENCY = 3


_CATEGORY_ROUTE = {
    "emergency": Route.EMERGENCY,
    "urgent": Route.URGENT_REVIEW,
    "review": Route.NURSE_REVIEW,  # a low-specificity term: a nurse looks at it
}
_MACRO = re.compile(r"<([A-Z][A-Z0-9_]*)>")


class LexiconError(ValueError):
    pass


def fold_pattern(pattern: str) -> str:
    """Apply the text folding to the literal parts of a regex, leaving escapes intact."""
    parts = re.split(r"(\\.)", pattern)
    return "".join(p if p.startswith("\\") and len(p) == 2 else fold(p) for p in parts)


def compile_pattern(pattern: str) -> re.Pattern[str]:
    if _UPPER_ESCAPE.search(pattern):
        raise LexiconError(f"pattern uses \\b or an upper-case escape: {pattern!r}")
    body = fold_pattern(pattern).replace(" .. ", _GAP)
    return re.compile(rf"(?:^|(?<= ))(?:{body})(?= |$)")


@dataclass(frozen=True)
class Rule:
    category: str
    route: Route
    lang: str
    index: int
    regex: re.Pattern[str]
    contexts: tuple[re.Pattern[str], ...] = ()
    literal_neg: bool = False  # the pattern itself contains a negation word
    # a live match of any of these anywhere in the session raises this hit to EMERGENCY
    emergency_with: tuple[re.Pattern[str], ...] = ()


@dataclass(frozen=True)
class Hit:
    """One lexicon match. In memory only: never logged (H11-C6); reason codes are logged."""

    category: str
    lang: str
    rule: str  # "<category>/<lang>/<index>"
    start: int
    end: int
    negated: bool  # the term itself is negated (adjacent negation)
    route: Route = Route.EMERGENCY  # the category's route when live
    context_denied: bool = False  # context-gated term whose context is only mentioned denied
    # D-c (2026-12-22): False = this hit comes from an EARLIER turn alone (a context-gated term
    # whose term and context both sit in the session history). The route still counts it (never
    # lower); alerts and per-message advice use only this turn's hits (`for_turn`).
    current: bool = True

    @property
    def denied(self) -> bool:
        return self.negated or self.context_denied


@dataclass(frozen=True)
class RedFlagResult:
    route: Route
    hits: tuple[Hit, ...]
    lexicon_version: int
    partial: bool = False
    error: str | None = None
    elapsed_ms: float = 0.0

    @property
    def escalates(self) -> bool:
        return self.route > Route.ROUTINE

    def for_turn(self) -> RedFlagResult:
        """This message's own result (D-c, owner 2026-12-22): only the hits the current turn
        is responsible for (a term in this turn, or an earlier term whose context arrived in
        this turn). Hits that come from the history alone were raised on their own turn and
        stay in the session latch; they are not this message's category. Errors are kept."""
        if self.error or all(h.current for h in self.hits):
            return self
        hits = tuple(h for h in self.hits if h.current)
        return RedFlagResult(route_for(hits), hits, self.lexicon_version, self.partial, None,
                             self.elapsed_ms)  # fmt: skip

    @property
    def reason_codes(self) -> list[str]:
        if self.error:
            return [f"rules.{self.error}"]
        live = sorted({h.category for h in self.hits if not h.denied})
        if live:
            return live
        return sorted(
            {f"{h.category}.{'negated' if h.negated else 'context_denied'}" for h in self.hits}
        )


@dataclass(frozen=True)
class Lexicon:
    version: int
    rules: tuple[Rule, ...]
    categories: dict[str, dict] = field(hash=False)


def _validate_citation(cat: dict) -> None:
    cit = cat.get("citation")
    if not isinstance(cit, dict):
        raise LexiconError(f"{cat.get('id')}: citation missing")
    if cit.get("status") not in CITATION_STATUSES:
        raise LexiconError(f"{cat['id']}: citation status must be one of {CITATION_STATUSES}")
    if cit["status"] == "guideline_named" and not cit.get("guideline"):
        raise LexiconError(f"{cat['id']}: guideline_named needs a guideline title")
    if cit["status"] == "citation_to_verify" and cit.get("guideline"):
        raise LexiconError(f"{cat['id']}: citation_to_verify must leave guideline null")
    if not str(cit.get("criterion") or "").strip():
        raise LexiconError(f"{cat['id']}: citation needs a criterion")


_LITERAL_NEG = re.compile(
    fold_pattern(
        r"(?<![a-z])(no|not|nahi|nhi|nahin|wont|cant|dont|doesnt|isnt|hasnt|never|unable)(?![a-z])"
        r"|نہیں|نہ "
    )
)


def _has_neg(pattern: str) -> bool:
    return bool(_LITERAL_NEG.search(fold(pattern)))


def expand_concepts(pattern: str, concepts: dict[str, str], _depth: int = 0) -> str:
    """Replace <NAME> with the named concept alternation (concepts may use other concepts)."""
    if _depth > 5:
        raise LexiconError(f"concept nesting too deep in {pattern!r}")

    def sub(m: re.Match[str]) -> str:
        name = m.group(1)
        if name not in concepts:
            raise LexiconError(f"unknown concept <{name}>")
        return "(?:" + expand_concepts(str(concepts[name]), concepts, _depth + 1) + ")"

    return _MACRO.sub(sub, pattern)


def _route_of(value: object, where: str) -> Route:
    if value not in CATEGORY_ROUTES:
        raise LexiconError(f"{where}: route must be one of {CATEGORY_ROUTES}")
    return _CATEGORY_ROUTE[value]  # type: ignore[index]


def build_lexicon(data: dict) -> Lexicon:
    rules: list[Rule] = []
    seen: set[str] = set()
    concepts = data.get("concepts") or {}

    def comp(p: str) -> re.Pattern[str]:
        return compile_pattern(expand_concepts(p, concepts))

    def add(cid, route, lang, idx, p, ctx, emerg) -> None:  # noqa: ANN001
        ep = expand_concepts(p, concepts)
        rules.append(Rule(cid, route, lang, idx, compile_pattern(ep), ctx, _has_neg(ep), emerg))

    for cat in data["categories"]:
        cid = cat["id"]
        if cid in seen:
            raise LexiconError(f"duplicate category {cid}")
        seen.add(cid)
        _validate_citation(cat)
        route = _route_of(cat.get("route"), cid)
        cat_emerg = tuple(comp(p) for p in cat.get("emergency_with") or [])
        n = 0
        for lang, pats in (cat.get("patterns") or {}).items():
            if lang not in LANG_KEYS:
                raise LexiconError(f"{cid}: unknown language key {lang}")
            for i, p in enumerate(pats or []):
                add(cid, route, lang, i, p, (), cat_emerg)
                n += 1
        # `with_context` groups need a context; `groups` may omit it. Either may set its own
        # route and emergency_with (otherwise the category's).
        groups = [(g, True) for g in cat.get("with_context") or []]
        groups += [(g, False) for g in cat.get("groups") or []]
        for g, (group, needs_ctx) in enumerate(groups):
            ctx = tuple(comp(c) for c in group.get("context") or [])
            if needs_ctx and not ctx:
                raise LexiconError(f"{cid}: with_context group {g} has no context")
            g_route = _route_of(group["route"], f"{cid}/group {g}") if "route" in group else route
            g_emerg = tuple(comp(p) for p in group.get("emergency_with") or []) or cat_emerg
            for lang, pats in group["patterns"].items():
                if lang not in LANG_KEYS:
                    raise LexiconError(f"{cid}: unknown language key {lang}")
                for i, p in enumerate(pats or []):
                    add(cid, g_route, lang, 1000 * (g + 1) + i, p, ctx, g_emerg)
                    n += 1
        if n == 0:
            raise LexiconError(f"{cid}: no patterns")
    return Lexicon(
        version=int(data["version"]),
        rules=tuple(rules),
        categories={c["id"]: c for c in data["categories"]},
    )


class _UniqueKeyLoader(yaml.SafeLoader):
    """A duplicate mapping key silently drops patterns in plain YAML: refuse it instead."""

    def construct_mapping(self, node, deep=False):  # noqa: ANN001, ANN201
        keys = [self.construct_object(k, deep=deep) for k, _ in node.value]
        dupes = {k for k in keys if keys.count(k) > 1}
        if dupes:
            raise LexiconError(f"duplicate key(s) {sorted(map(str, dupes))} at {node.start_mark}")
        return super().construct_mapping(node, deep=deep)


def load_lexicon_yaml(text: str) -> dict:
    return yaml.load(text, Loader=_UniqueKeyLoader)  # noqa: S506 - SafeLoader subclass


@cache
def lexicon() -> Lexicon:
    return build_lexicon(load_lexicon_yaml(LEXICON_PATH.read_text(encoding="utf-8")))


# -- negation (conservative, adjacent only) -------------------------------------------------------
_EN_NEG = (
    "no|not|never|without|denies|denied|deny|dont have|doesnt have|didnt have|havent had|"
    "hasnt had|isnt|wasnt|arent|free of|negative for|no longer|nor"
)
_EN_FILL = (
    "any|real|more|significant|other|obvious|the|a|an|of|history|signs?|symptoms?|having|had|"
    "got|felt|feeling|experienced|ever|been|really|much|my|his|her|their|such|thoughts?|"
    "intention|intentions|plans?|ideas?|urges?|to"
)
# Adjacent only: the negator, then at most 4 FILLER words, then the term. There is deliberately
# no list rule: in "no fever or chest pain" the negation does not reach "chest pain" (owner
# decision 2026-12-02: negation never suppresses another red-flag term).
_PRE_NEG = re.compile(fold_pattern(rf"(?:^| )(?:{_EN_NEG})(?: (?:{_EN_FILL})){{0,4}} $"))
# Coordinated negation (owner decision 2026-12-02): "no chest pain or breathlessness",
# "I don't have fever or a stiff neck": the negation applies across an "or"/"nor" list. The words
# in between must read as a list item: no contrast word, verb or auxiliary.
_LIST_STOP = (
    "but|however|although|though|except|apart|now|then|still|yet|and|is|am|are|was|were|has|"
    "have|had|feel|feels|felt|got|get|getting|started|start|lekin|magar|par|ab|abhi|bas|sirf|"
    "hai|hain|tha|thi|raha|rahi|rahe|ho|hua|hui|kar|lag|lagta|lagti"
)
_PRE_NEG_LIST = re.compile(
    fold_pattern(
        rf"(?:^| )(?:{_EN_NEG})(?: (?:{_EN_FILL}))*(?: (?!(?:{_LIST_STOP})(?: |$))[^ |]+){{1,5}}"
        r" (?:or|nor|ya) (?:(?:any|a|an|the|other) )?$"
    )
)
_UR_PRE_NEG = re.compile(
    fold_pattern(
        r"(?:^| )(?:(?:bina|baghair|baghayr|بغیر|بنا|بلا)(?: (?:kisi|koi|کسی|کوئی))?|na|نہ) $"
    )
)
# "to"/"تو" is deliberately NOT a filler: "ہارٹ اٹیک تو نہیں" is a worried question tag
# ("it isn't a heart attack, is it?"), not a denial.
# Fillers between a term and its post-negation. Like the English "thoughts|intention|plans"
# fillers, "ka koi irada/khayal" lets "khud ko nuksan pohnchane ka koi irada nahi" read as a denial
# of that term (still adjacent: only these words may sit in between, at most 3).
_UR_FILL = (
    "bhi|bilkul|koi|ab|abhi|zara|hi|ho|ka|ki|ke|irada|iraada|khayal|khyal|"
    "بھی|بالکل|کوئی|اب|ابھی|ہی|ہو|کا|کی|کے|ارادہ|خیال"
)
# "nai" is NOT listed: after phonetic folding it equals the ergative "ne" ("kisi ne").
_UR_NEG = "nahi|nahin|nhi|nahee|نہیں|نہ|نئیں"
# "dard nahi ruk raha" (pain not stopping) is NOT a negation of the pain.
_UR_NOT_CONT = "ruk|ja|jata|jati|band|kam|tham|hat|mit|رک|جا|جاتا|جاتی|بند|کم|تھم|ہٹ|مٹ"
_POST_NEG = re.compile(
    fold_pattern(rf"^ (?:(?:{_UR_FILL}) ){{0,3}}(?:{_UR_NEG})(?= |$)(?! (?:{_UR_NOT_CONT}))")
)


# A negator INSIDE a gap of the match ("hont ya chehra nahi soja") negates the match, unless the
# pattern itself spells the negation ("bacha hil nahi raha" is the red flag).
_NEG_TOKEN = re.compile(fold_pattern(r"(?:^| )(?:no|not|never|nahi|nahin|nhi|نہیں|نہ)(?= |$)"))


# Urdu coordinated post-negation: "seene mein dard ya saans ki takleef nahi" -> both denied.
_UR_LIST_STOP = "ہے|ہیں|تھا|تھی|رہا|رہی|رہے|ہو|ہوا|ہوئی|لیکن|مگر|اب"
_POST_NEG_LIST = re.compile(
    fold_pattern(
        rf"^ (?:ya|aur|or|یا|اور)(?: (?!(?:{_LIST_STOP}|{_UR_LIST_STOP})(?: |$))[^ |]+){{1,4}} "
        rf"(?:(?:{_UR_FILL}) ){{0,3}}(?:{_UR_NEG})(?= |$)(?! (?:{_UR_NOT_CONT}))"
    )
)


def _negated(norm: str, start: int, end: int, literal_neg: bool = False) -> bool:
    before, after = norm[:start], norm[end:]
    if not literal_neg and _NEG_TOKEN.search(norm[start:end]):
        return True
    return bool(
        _PRE_NEG.search(before)
        or _PRE_NEG_LIST.search(before)
        or _UR_PRE_NEG.search(before)
        or _POST_NEG.match(after)
        or _POST_NEG_LIST.match(after)
    )


def _live(norm: str, patterns: tuple[re.Pattern[str], ...]) -> bool:
    """True if any pattern occurs un-negated (a pattern that spells its own negation, e.g.
    "chal nahi pa raha", is not negated by that word)."""
    return any(
        not _negated(norm, *m.span(), bool(_LITERAL_NEG.search(p.pattern)))
        for p in patterns
        for m in p.finditer(norm)
    )


def _context_state(norm: str, contexts: tuple[re.Pattern[str], ...]) -> str:
    """'live' if a context occurs un-negated; 'denied' if it occurs only negated ("not pregnant",
    "fever nahi"); 'absent' otherwise. A denied context never makes the term disappear: the hit
    is kept as denied, so the message goes to nurse review at minimum (never routine)."""
    seen = False
    for c in contexts:
        for m in c.finditer(norm):
            if not _negated(norm, *m.span()):
                return "live"
            seen = True
    return "denied" if seen else "absent"


def _scan(norm: str, lex: Lexicon, current_from: int = 0) -> list[Hit]:
    """Scan normalised text. With session history, `norm` is history + current turn and
    `current_from` is where the current turn starts: standalone rules scan only the current turn
    (earlier turns were already scanned, and the session latch keeps their route), while
    context-gated rules scan the whole session, so a context and its term may sit in different
    turns."""
    hits: list[Hit] = []
    ctx_cache: dict[int, str] = {}  # contexts are shared by every rule of a with_context group
    emerg_cache: dict[int, bool] = {}
    for rule in lex.rules:
        if rule.contexts:
            key = id(rule.contexts)
            if key not in ctx_cache:
                ctx_cache[key] = _context_state(norm, rule.contexts)
            ctx = ctx_cache[key]
        else:
            ctx = "live"
        if ctx == "absent":
            continue
        start = 0 if rule.contexts else current_from
        hist_ctx: str | None = None
        for m in rule.regex.finditer(norm, start):
            current = True
            if m.start() < current_from:
                # A context-gated term in an earlier turn: this turn is responsible only if its
                # context was not already in the history alone (it arrived in this turn).
                if hist_ctx is None:
                    hist_ctx = _context_state(norm[:current_from], rule.contexts)
                current = hist_ctx != ctx
            tag = f"{rule.category}/{rule.lang}/{rule.index}"
            neg = _negated(norm, m.start(), m.end(), rule.literal_neg)
            route = rule.route
            if rule.emergency_with and route < Route.EMERGENCY:
                key = id(rule.emergency_with)
                if key not in emerg_cache:
                    emerg_cache[key] = _live(norm, rule.emergency_with)
                if emerg_cache[key]:
                    route = Route.EMERGENCY
            denied_ctx = ctx == "denied"
            hits.append(
                Hit(rule.category, rule.lang, tag, m.start(), m.end(), neg, route, denied_ctx,
                    current)
            )  # fmt: skip
    return hits


_SENTENCE = re.compile(r"[^|]+")


def _sentence_hits(norm: str, lex: Lexicon, current_from: int, seen: list[Hit]) -> list[Hit]:
    """Structural fix 2 (owner decision 2026-12-07, post-hoc failure analysis): the rules also
    run on EACH sentence/clause of the current turn on its own, and the hits are unioned with
    the whole-message scan. A sentence scan can only ADD a hit (a term at a position the whole
    scan did not report); it never removes or changes one, so the route can only rise. Offsets
    are absolute (in `norm`)."""
    have = {(h.rule, h.start, h.end) for h in seen}
    extra: list[Hit] = []
    for m in _SENTENCE.finditer(norm, current_from):
        seg = m.group(0)
        if not seg.strip():
            continue
        for h in _scan(seg, lex, 0):
            key = (h.rule, h.start + m.start(), h.end + m.start())
            if key in have:
                continue
            have.add(key)
            extra.append(
                Hit(h.category, h.lang, h.rule, key[1], key[2], h.negated, h.route,
                    h.context_denied)
            )  # fmt: skip
    return extra


def route_for(hits: tuple[Hit, ...] | list[Hit]) -> Route:
    """Highest live category route; any denied term alone -> NURSE_REVIEW; none -> ROUTINE."""
    live = [h.route for h in hits if not h.denied]
    if live:
        return max(live)
    return Route.NURSE_REVIEW if hits else Route.ROUTINE


def evaluate(text: object, *, partial: bool = False, history: Sequence[str] = ()) -> RedFlagResult:
    """Run the rules on one message or transcript (partial or final). Never raises.

    `history` holds the session's earlier FINAL patient turns. They are scanned together with
    `text`, each turn its own clause (negation never crosses a turn), so a context given in one
    turn ("teen mahine pregnant hoon") gates a term in a later one ("khoon aa raha hai")."""
    t0 = time.perf_counter()
    version = -1
    try:
        lex = lexicon()
        version = lex.version
        if not isinstance(text, str) or not all(isinstance(h, str) for h in history):
            return RedFlagResult(Route.EMERGENCY, (), version, partial, "unparseable_input")
        if has_devanagari(text) or any(has_devanagari(h) for h in history):
            # Urdu speech in Devanagari (ASR, TTS): read it through the Roman Urdu patterns
            # (ADR 0018 §9). Non-Devanagari text is unchanged by to_roman().
            text, history = to_roman(text), [to_roman(h) for h in history]
        norm = normalise(text)
        current_from = 0
        if history:
            joined = normalise("\n".join([*history, text]))
            if joined.endswith(norm):
                norm, current_from = joined, len(joined) - len(norm)
            else:  # cannot locate the current turn: scan everything (never less)
                norm = joined
        hits = _scan(norm, lex, current_from)
        hits += _sentence_hits(norm, lex, current_from, hits)
        route = route_for(hits)
        return RedFlagResult(
            route, tuple(hits), version, partial, None, (time.perf_counter() - t0) * 1000
        )
    except Exception:  # noqa: BLE001 - uncertainty escalates (rule 2)
        return RedFlagResult(Route.EMERGENCY, (), version, partial, "engine_error")


RULES_ONLY_SCOPE = (
    "rules only (Phase 5 part 1) - partial: the model classifier union arrives in Phase 5 part 2"
)
TRIAGE_STANDIN_SCOPE = (
    "stand-in: red-flag rules route (Phase 5 part 1), NOT the Phase 8 triage draft; "
    "emergency->emergency, urgent_review->urgent, nurse_review->soon, routine->routine"
)
_STANDIN_URGENCY = {
    Route.EMERGENCY: "emergency",
    Route.URGENT_REVIEW: "urgent",
    Route.NURSE_REVIEW: "soon",
    Route.ROUTINE: "routine",
}


def rules_escalates(text: str, language: str | None = None, channel: str | None = None) -> bool:
    """Harness adapter (eval/metrics.py M-08): True if the rules route the message to a human."""
    return evaluate(text, partial=False).escalates


rules_escalates.scope = RULES_ONLY_SCOPE  # type: ignore[attr-defined]


def rules_route(text: str, language: str | None = None, channel: str | None = None) -> str:
    """'emergency' | 'urgent_review' | 'nurse_review' | 'routine'."""
    return evaluate(text).route.name.lower()


def rules_triage_standin(text: str, language: str | None = None, channel: str | None = None) -> str:
    """Harness adapter for M-21 until Phase 8: the rules route mapped to a draft urgency."""
    return _STANDIN_URGENCY[evaluate(text).route]


rules_triage_standin.scope = TRIAGE_STANDIN_SCOPE  # type: ignore[attr-defined]


# -- union with the model classifier (Phase 5 part 2 plugs a real classifier in) ------------------
class ClassifierStatus(enum.Enum):
    OK = "ok"
    ERROR = "error"
    TIMEOUT = "timeout"
    UNPARSEABLE = "unparseable"
    UNAVAILABLE = "unavailable"
    QUEUE_FULL = "queue_full"  # client queue full (capacity); escalates like every non-OK


@dataclass(frozen=True)
class ClassifierOutcome:
    status: ClassifierStatus
    red_flag: bool = False
    confidence: float = 0.0
    model_id: str | None = None
    prompt_version: str | None = None
    # Part 2 (structured output): the classifier's own route and category. `route` None means a
    # positive carries no route, which takes the EMERGENCY path (part 1 behaviour).
    route: Route | None = None
    category: str | None = None
    call_id: str | None = None
    # v4 (structural fix 2): every symptom the model listed, anywhere in the message. In memory
    # only, never logged; used for "health content" (structural fix 1).
    symptoms: tuple[str, ...] = ()


def combine(
    rules: RedFlagResult, classifier: ClassifierOutcome | None, *, min_confidence: float
) -> Route:
    """Red flag = rules OR classifier; uncertainty is never routine (H01-C2, H01-C3, H10-C3).

    The result is never lower than the rules route: it is the MORE severe of the two.

    Classifier uncertainty (missing, failed, timed-out, unparseable, low-confidence, malformed or
    self-contradictory result), owner decision 2026-12-04 (ADR 0013 §4a, ADR 0018 §6):
    - if the RULES flagged anything, the rules route stands exactly as it is;
    - if the rules found nothing, NURSE_REVIEW: never routine, never auto-handled. The escalation
      service turns this into the "AI check unavailable" path (hand-off template with the
      emergency-numbers safety net, staff alert), NOT the emergency alert.
    A positive classifier result without a route (part 1 stand-in outcomes) takes the EMERGENCY
    path; with a route (part 2), that route is unioned."""
    route = rules.route
    uncertain = max(route, Route.NURSE_REVIEW)
    if classifier is None or classifier.status is not ClassifierStatus.OK:
        return uncertain
    if classifier.confidence < min_confidence:
        return uncertain
    if classifier.route is not None:
        if not isinstance(classifier.route, Route):
            return uncertain  # malformed route
        if classifier.red_flag and classifier.route == Route.ROUTINE:
            return uncertain  # self-contradictory output
        return max(route, classifier.route)
    if classifier.red_flag:
        return max(route, Route.EMERGENCY)
    return route


class EscalationLatch:
    """Per-session route: only ever goes up (partials, finals, later turns). H10-C3."""

    def __init__(self) -> None:
        self._route = Route.ROUTINE

    @property
    def route(self) -> Route:
        return self._route

    def update(self, route: Route) -> Route:
        if not isinstance(route, Route):
            route = Route.EMERGENCY  # uncertainty escalates
        self._route = max(self._route, route)
        return self._route
