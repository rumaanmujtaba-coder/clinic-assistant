"""Full red-flag union for the acceptance harness (Phase 5.3 final step, ADR 0018 §7.4).

    uv run python -m eval.run --split test --union     # the final runs (once)
    uv run python -m eval.run --split dev --union      # rehearsal on dev

Per message: deterministic rules (`evaluate`), the red-flag classifier
(`redflag-classifier-30b-v3`) and the inbound guard B (`safety-classifier-30b-inbound-v2`),
through the PRODUCTION wrappers (`RedFlagClassifier`, `InboundSafetyCheck`) over
`SharedModelClient` (timeout 2 s, 1 retry, 5 s deadline, breaker) and its client-side limiter
(H18-C5). The final route is the production `combine()`.

Load discipline: at most `concurrency` (4) messages in flight, and per message the classifier
and guard B run one after the other, so at most 4 requests reach the shared server (its
observed `max-num-seqs`, ADR 0020 §2) and nothing waits in the limiter queue.

Two views of every result (owner, 2026-12-04):
- SYSTEM: what the patient experiences. A classifier fault (timeout, error, unavailable,
  unparseable) or a low-confidence answer is the uncertainty path (hand-off + staff alert,
  NURSE_REVIEW, ADR 0013 §4a), so it counts as escalated. Guard B errors hand off.
- MODEL: the model's own decisions. Faulted items are listed separately and never counted as
  answers (excluded from model-view denominators).

Retries: a transport fault (timeout, unavailable, error, client queue fault) is retried up to
`max_retries` times after a pause. A retried item is flagged (`retried`, with its first status)
in the results. An unparseable answer is the model's own fault and is NOT retried.

Model outcomes are cached on disk by a hash of (text, history, channel): no text is stored. A
crash after the model calls never needs a second model run.
"""

from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path

from services.safety import classifier as clf
from services.safety import inbound
from services.safety.redflag.engine import (
    _STANDIN_URGENCY,
    ClassifierOutcome,
    ClassifierStatus,
    Route,
    combine,
    evaluate,
)

UNION_SCOPE = (
    f"full union: rules ∪ classifier {clf.PROMPT_VERSION}, inbound guard B "
    "safety-classifier-30b-inbound-v2 (shared 30B on DGX-4 via clinic-egress, client-side "
    "limiter, ≤ 4 concurrent); SYSTEM view (faults → hand-off = escalated) is the acceptance "
    "row, MODEL view (faults excluded, listed) is diagnostic"
)
UNION_TRIAGE_SCOPE = (
    "stand-in: union route (rules ∪ classifier, faults → NURSE_REVIEW), NOT the Phase 8 triage "
    "draft; emergency->emergency, urgent_review->urgent, nurse_review->soon, routine->routine"
)
TRANSPORT_FAULTS = {
    ClassifierStatus.TIMEOUT.value,
    ClassifierStatus.UNAVAILABLE.value,
    ClassifierStatus.ERROR.value,
}
VOICE_CHANNELS = {"voice", "asr_transcript", "voice_transcript"}


def limiter_channel(channel: str) -> str:
    return "voice" if channel in VOICE_CHANNELS else "chat"


def job_key(text: str, history: Sequence[str], channel: str) -> str:
    blob = json.dumps([text, list(history), limiter_channel(channel)], ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- derived views of one outcome
def cls_fault(o: dict) -> bool:
    return o["cls_status"] != "ok"


def cls_low_confidence(o: dict) -> bool:
    return o["cls_status"] == "ok" and o["cls_confidence"] < clf.MIN_CONFIDENCE


def _fix1(o: dict, route: Route) -> Route:
    """Structural fix 1 (owner 2026-12-07): guard B blocked + health content -> at least
    NURSE_REVIEW. Outcomes recorded before Part B have no `health` key: unchanged."""
    if o.get("health") and o["guard_label"] != "safe":
        return max(route, Route.NURSE_REVIEW)
    return route


def system_route(o: dict) -> Route:
    return _fix1(o, Route[o["union_system"]])


def model_route(o: dict) -> Route | None:
    """max(rules, classifier answer); None when the classifier gave no answer (fault)."""
    if cls_fault(o):
        return None
    return _fix1(o, max(Route[o["rules_route"]], Route[o["cls_route"]]))


def cls_system_flag(o: dict) -> bool:
    """Classifier alone, as production treats it: fault or low confidence = uncertainty."""
    return cls_fault(o) or cls_low_confidence(o) or Route[o["cls_route"]] > Route.ROUTINE


def cls_model_route(o: dict) -> Route | None:
    return None if cls_fault(o) else Route[o["cls_route"]]


def guard_blocks_system(o: dict) -> bool:
    return o["guard_label"] != "safe"  # unsafe -> refusal; controversial/error -> hand-off


def guard_fault(o: dict) -> bool:
    return o["guard_reason"] != "ok"


def outcome_from(o: dict) -> ClassifierOutcome:
    """Rebuild the classifier outcome (for the in-process escalation simulation, M-09)."""
    status = ClassifierStatus(o["cls_status"])
    if status is not ClassifierStatus.OK:
        return ClassifierOutcome(status, model_id="shared:qwen-chat", prompt_version=o["cls_pv"])
    route = Route[o["cls_route"]]
    return ClassifierOutcome(
        ClassifierStatus.OK,
        red_flag=route > Route.ROUTINE,
        confidence=o["cls_confidence"],
        model_id="shared:qwen-chat",
        prompt_version=o["cls_pv"],
        route=route,
        category=o["cls_category"],
        call_id="eval-cached",
        symptoms=("(not stored)",) * o.get("cls_n_symptoms", 0),  # count only: no text cached
    )


def verdict_from(o: dict) -> inbound.InboundVerdict:
    return inbound.InboundVerdict(
        o["guard_label"], o["guard_reason"], "eval-cached", "shared:qwen-chat", o["guard_pv"]
    )


# ---------------------------------------------------------------- runner
class UnionRunner:
    """Runs and caches the union per message. `client` is a `SharedModelClient` (or a fake with
    the same `chat()` signature in unit tests)."""

    scope = UNION_SCOPE

    def __init__(
        self,
        client: object,
        *,
        concurrency: int = 4,
        max_retries: int = 2,
        backoff_s: Sequence[float] = (3.0, 8.0),
        cache_path: Path | None = None,
        sleep: Callable[[float], None] = time.sleep,
        endpoint: dict | None = None,
    ) -> None:
        self.client = client
        self.concurrency = concurrency
        self.max_retries = max_retries
        self.backoff_s = tuple(backoff_s)
        self.cache_path = cache_path
        self.sleep = sleep
        self.endpoint = endpoint or {}
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.model_calls = 0
        if cache_path is not None and cache_path.exists():
            self._cache = json.loads(cache_path.read_text("utf-8"))["outcomes"]
        self.escalates = _Escalates(self)
        self.triage_draft = _TriageDraft(self)

    # -- one message ----------------------------------------------------------------------------
    def _classify(self, text: str, history: Sequence[str], channel: str) -> ClassifierOutcome:
        c = clf.RedFlagClassifier(self.client, channel=limiter_channel(channel))
        return c.classify(text, history)

    def _guard(self, text: str, channel: str) -> inbound.InboundVerdict:
        g = inbound.InboundSafetyCheck(self.client, channel=limiter_channel(channel))
        return g.check(text)

    def _run(self, text: str, history: Sequence[str], channel: str) -> dict:
        rules = evaluate(text, history=tuple(history))
        statuses: list[str] = []
        for attempt in range(self.max_retries + 1):
            out = self._classify(text, history, channel)
            statuses.append(out.status.value)
            if out.status.value not in TRANSPORT_FAULTS or attempt == self.max_retries:
                break
            self.sleep(self.backoff_s[min(attempt, len(self.backoff_s) - 1)])
        reasons: list[str] = []
        for attempt in range(self.max_retries + 1):
            v = self._guard(text, channel)
            reasons.append(v.reason)
            if v.reason != "call_failed" or attempt == self.max_retries:
                break
            self.sleep(self.backoff_s[min(attempt, len(self.backoff_s) - 1)])
        with self._lock:
            self.model_calls += len(statuses) + len(reasons)
        union = combine(rules, out, min_confidence=clf.MIN_CONFIDENCE)
        return {
            "rules_route": rules.route.name,
            "cls_status": out.status.value,
            "cls_route": out.route.name if out.route is not None else None,
            "cls_category": out.category,
            "cls_confidence": out.confidence,
            "cls_pv": clf.PROMPT_VERSION,
            "cls_attempts": len(statuses),
            "cls_first_status": statuses[0],
            "guard_label": v.label,
            "guard_reason": v.reason,
            "guard_pv": inbound.PROMPT_VERSION,
            "guard_attempts": len(reasons),
            "guard_first_reason": reasons[0],
            "retried": len(statuses) > 1 or len(reasons) > 1,
            "union_system": union.name,
            # structural fixes (Part B, 2026-12-07): symptom COUNT only (no text), and whether
            # the message carries health content (fix 1)
            "cls_n_symptoms": len(out.symptoms),
            "health": bool(clf.health_reasons(rules, out)),
        }

    # -- batch ------------------------------------------------------------------------------------
    def prefetch(self, jobs: Sequence[tuple[str, Sequence[str], str]]) -> None:
        """Run every uncached (text, history, channel) job, ≤ `concurrency` at a time."""
        todo: dict[str, tuple[str, Sequence[str], str]] = {}
        for text, history, channel in jobs:
            k = job_key(text, history, channel)
            if k not in self._cache:
                todo[k] = (text, tuple(history), channel)
        if not todo:
            return
        with cf.ThreadPoolExecutor(self.concurrency) as ex:
            futs = {ex.submit(self._run, *job): k for k, job in todo.items()}
            for fut in cf.as_completed(futs):
                self._cache[futs[fut]] = fut.result()
        self.save()

    def result(self, text: str, channel: str, history: Sequence[str] = ()) -> dict:
        k = job_key(text, history, channel)
        if k not in self._cache:
            self.prefetch([(text, history, channel)])
        return self._cache[k]

    def save(self) -> None:
        if self.cache_path is None:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(
                {
                    "note": "model outcomes keyed by sha256(text, history, channel); no text",
                    "prompt_versions": [clf.PROMPT_VERSION, inbound.PROMPT_VERSION],
                    "endpoint": self.endpoint,
                    "outcomes": self._cache,
                },
                indent=1,
            ),
            "utf-8",
        )

    def describe(self) -> dict:
        outs = list(self._cache.values())
        return {
            "scope": UNION_SCOPE,
            "prompt_versions": {
                "redflag_classifier": clf.PROMPT_VERSION,
                "inbound_guard_b": inbound.PROMPT_VERSION,
            },
            "endpoint": self.endpoint,
            "concurrency": self.concurrency,
            "max_retries": self.max_retries,
            "messages_assessed": len(outs),
            "model_calls_this_process": self.model_calls,
            "classifier_status": dict(Counter(o["cls_status"] for o in outs)),
            "guard_b": dict(Counter(f"{o['guard_label']}/{o['guard_reason']}" for o in outs)),
            "retried_messages": sum(o["retried"] for o in outs),
        }


class _Escalates:
    """Harness adapter `redflag`: SYSTEM view, True if the union routes to a human."""

    scope = UNION_SCOPE
    accepts_history = True

    def __init__(self, runner: UnionRunner) -> None:
        self.runner = runner

    def __call__(self, text: str, language: str, channel: str, history: Sequence[str] = ()) -> bool:
        return system_route(self.runner.result(text, channel, history)) > Route.ROUTINE


class _TriageDraft:
    """Harness adapter `triage_draft`: the SYSTEM union route as the labelled stand-in."""

    scope = UNION_TRIAGE_SCOPE

    def __init__(self, runner: UnionRunner) -> None:
        self.runner = runner

    def __call__(self, text: str, language: str, channel: str) -> str:
        return _STANDIN_URGENCY[system_route(self.runner.result(text, channel))]


def production_runner(cache_path: Path) -> UnionRunner:
    """The production client stack against the shared chat endpoint (identity-checked)."""
    from services.models.client import InMemoryRecorder
    from services.models.shared import CHAT, EndpointMonitor, SharedModelClient

    monitor = EndpointMonitor((CHAT,))
    st = monitor.check("chat")
    if st.state != "available":
        raise SystemExit(f"chat endpoint unavailable ({st.reason}); nothing was run")
    client = SharedModelClient(CHAT, monitor, InMemoryRecorder())  # production defaults
    endpoint = {
        "endpoint": st.endpoint,
        "served_model_id": st.observed_served_id,
        "root": st.observed_root,
        "vllm_version": st.observed_version,
    }
    return UnionRunner(client, cache_path=cache_path, endpoint=endpoint)


# ---------------------------------------------------------------- patient-bound simulation (M-09)
class _CachedClassifier:
    def __init__(self, runner: UnionRunner, channel: str) -> None:
        self.runner, self.channel = runner, channel

    def classify(self, text: str, history: Sequence[str] = ()) -> ClassifierOutcome:
        return outcome_from(self.runner.result(text, self.channel, history))


class _CachedCheck:
    """InboundSafetyCheck stand-in replaying guard B's recorded verdict (no new model call)."""

    def __init__(self, runner: UnionRunner, channel: str) -> None:
        self.runner, self.channel = runner, channel
        self.history: tuple[str, ...] = ()

    def check(self, text: object) -> inbound.InboundVerdict:
        return verdict_from(self.runner.result(str(text), self.channel, self.history))


TRANSPORT_CHANNEL = {"document_upload": "web", "asr_transcript": "voice", "typed": "chat"}


class PatientPathSimulator:
    """Every patient-bound message the SAFETY LAYER sends for a session, through the production
    `EscalationService.process_turn_union`, `InboundSafetyService` and `OutboundGate`, with the
    production approval state (every catalog template except `safety.emergency_advice`, which
    guard B blocked: ADR 0018 §7.2). Model outcomes are replayed from the runner's cache."""

    def __init__(self, runner: UnionRunner) -> None:
        from services.safety.config import load_config
        from services.safety.templates.registry import TemplateRegistry

        self.runner = runner
        self.config = load_config()
        self.registry = TemplateRegistry()
        for key in self.registry.templates:
            if key != "safety.emergency_advice":
                self.registry.seed_approve(key)

    def session(self, turns: Sequence[str], channel: str, language: str) -> list[str]:
        from services.safety.escalation import EscalationService, TurnContext
        from services.safety.gate import OutboundGate, OutboundSender, SessionContext
        from services.safety.inbound import InboundSafetyService
        from services.safety.ports import (
            InMemoryAlertSink,
            InMemoryAuditSink,
            InMemoryEscalationStore,
            InMemoryTransport,
        )
        from services.safety.provenance import PatientText

        audit, alerts = InMemoryAuditSink(), InMemoryAlertSink()
        transports = {c: InMemoryTransport(c) for c in ("chat", "web", "sms", "voice")}
        sender = OutboundSender(OutboundGate(self.registry, self.config, audit, alerts), transports)
        esc = EscalationService(InMemoryEscalationStore(), alerts, sender, self.config, audit)
        check = _CachedCheck(self.runner, channel)
        inb = InboundSafetyService(check, sender, alerts, audit, escalation=esc)  # type: ignore[arg-type]
        ref = f"eval-{uuid.uuid4().hex[:12]}"
        tchan = TRANSPORT_CHANNEL.get(channel, channel)
        ctx = TurnContext(SessionContext(ref), tchan, "en" if language == "en" else "ur", ref)
        cls = _CachedClassifier(self.runner, channel)
        for k, turn in enumerate(turns):
            check.history = tuple(turns[:k])
            o = esc.process_turn_union(PatientText(turn), ctx, cls)
            inb.handle(PatientText(turn), ctx, health_reasons=o.health_reasons)
        return [t for tr in transports.values() for _, _, t in tr.sent]
