"""Shared model endpoints on DGX-4: identity pinning, availability, degradation (ADR 0016, 0020).

The evaluated pipeline uses three services run by another team on DGX-4 (spark-b969), reached
from this machine (DGX-3) through clinic-egress (ADR 0020). We cannot pin
their image or revision, so we pin what they REPORT and refuse to use them when it changes:

- `EndpointMonitor.check()` reads `/v1/models` (served id + root) and `/version` (vLLM version)
  with a short timeout. Any difference from the expected identity, or any fetch failure, marks
  the endpoint UNAVAILABLE. Checked at startup and every `interval_s` (default 180 s) by ONE
  process-wide monitor (`process_monitor()`), started in the app lifespan; a fault in a round is
  logged and the loop keeps running (H-1).
- `SharedModelClient` wraps `ModelClient`: while its endpoint is UNAVAILABLE a call fails at once
  (outcome `endpoint_unavailable`), and every call's record carries the endpoint URL, the served
  model id and the vLLM version observed at the last check (CLAUDE.md rule 4).
- `capabilities()` is the degradation table (design-doc §8 as amended by ADR 0016). The non-AI
  front-desk paths and the red-flag rules never depend on a model endpoint.

No request text is ever logged here (H11-C6). Base URLs come from LLM_URL / EMBED_URL /
RERANK_URL, set in the gitignored deploy/.env (the clinic-egress listeners).

Accepted identity depends on CLINIC_MODEL_PROFILE: `shared` (default) accepts ONLY what DGX-4
reported at discovery; `standalone` accepts ONLY our own pinned instances (vLLM 0.27.1, Hub
roots; ADR 0016 §6 / 0017). An unknown profile accepts nothing.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
import urllib.request
import weakref
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from services.models.client import (
    CallRecorder,
    ModelCallRecord,
    ModelClient,
    ModelResult,
    ModelUnavailable,
)
from services.models.limiter import OTHER, LimiterRejected, RequestLimiter, limiter_for
from services.models.registry import ServedModel

AVAILABLE, UNAVAILABLE, UNKNOWN = "available", "unavailable", "unknown"
STANDALONE_VLLM = "0.27.1"  # clinic-vllm:0.27.1, our own image (ADR 0015)


@dataclass(frozen=True)
class SharedEndpoint:
    name: str  # chat | embed | rerank
    url_env: str
    default_url: str
    served_id: str
    roots: tuple[str, ...]  # accepted /v1/models root on the shared (DGX-4) instance
    vllm_version: str  # /version reported by the shared (DGX-4) instance
    repo_id: str
    revision: str  # manifest pin (our standalone instances serve exactly this)
    standalone_root: str = ""  # /v1/models root of our standalone instance (Hub repo id)
    standalone_version: str = STANDALONE_VLLM

    def expected(self, profile: str | None = None) -> tuple[tuple[str, ...], str | None]:
        """(accepted roots, accepted vLLM version) for the deployment profile."""
        profile = profile or os.environ.get("CLINIC_MODEL_PROFILE", "shared")
        if profile == "shared":
            return self.roots, self.vllm_version
        if profile == "standalone":
            return (self.standalone_root or self.repo_id,), self.standalone_version
        return (), None  # unknown profile: nothing matches (fail closed)

    def base_url(self) -> str:
        return os.environ.get(self.url_env, self.default_url).rstrip("/")

    def as_served_model(self) -> ServedModel:
        return ServedModel(self.name, self.served_id, self.repo_id, self.revision)


# Discovered on DGX-4 2026-12-04 (ADR 0020, amending ADR 0016 §2). A change here is a reviewed
# decision, not a config tweak. Embed/rerank serve from local folders on DGX-4: their weight
# revision cannot be verified remotely (ADR 0020 known limitation); the root path is what we pin.
DGX4_VLLM = "0.23.1rc1.dev1067+g487dfb341"
CHAT = SharedEndpoint(
    "chat",
    "LLM_URL",
    "http://172.20.0.1:8103",
    "qwen-chat",
    ("Qwen/Qwen3-30B-A3B-Instruct-2507-FP8",),
    DGX4_VLLM,
    "Qwen/Qwen3-30B-A3B-Instruct-2507-FP8",
    "5a5a776300a41aaa681dd7ff0106608ef2bc90db",  # public Hub revision  # pragma: allowlist secret
)
EMBED = SharedEndpoint(
    "embed",
    "EMBED_URL",
    "http://172.20.0.1:8105",
    "qwen-embed",
    ("/home/tmc/Desktop/models/Qwen3-Embedding-0.6B",),
    DGX4_VLLM,
    "Qwen/Qwen3-Embedding-0.6B",
    "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3",  # public Hub revision  # pragma: allowlist secret
)
RERANK = SharedEndpoint(
    "rerank",
    "RERANK_URL",
    "http://172.20.0.1:8106",
    "qwen-rerank",
    ("/home/tmc/Desktop/models/Qwen3-Reranker-0.6B",),
    DGX4_VLLM,
    "Qwen/Qwen3-Reranker-0.6B",
    "e61197ed45024b0ed8a2d74b80b4d909f1255473",  # public Hub revision  # pragma: allowlist secret
)
SHARED = {e.name: e for e in (CHAT, EMBED, RERANK)}


@dataclass(frozen=True)
class EndpointStatus:
    name: str
    state: str  # available | unavailable | unknown
    reason: str  # ok | unreachable | model_mismatch | root_mismatch | version_mismatch | ...
    endpoint: str
    observed_served_id: str | None
    observed_root: str | None
    observed_version: str | None
    checked_at: dt.datetime | None


Fetch = Callable[[str, float], dict]


def _fetch_json(url: str, timeout_s: float) -> dict:
    with urllib.request.urlopen(url, timeout=timeout_s) as r:  # noqa: S310 - fixed local endpoints
        return json.loads(r.read())


_MONITORS: weakref.WeakSet[EndpointMonitor] = weakref.WeakSet()
_MONITORS_LOCK = threading.Lock()


def existing_monitors() -> list[EndpointMonitor]:
    """The monitors created so far in this process (read-only view; never creates or checks one).

    The admin health view reads their last results instead of calling DGX-4 itself."""
    with _MONITORS_LOCK:
        return list(_MONITORS)


def _log(event: str, **fields: object) -> None:
    """State changes and loop faults, at WARNING so they reach the container log. Names and
    reason codes only, never request text (H11-C6). Logging must never break the monitor."""
    try:
        import logging

        from services.api.log import log_event

        log_event(event, logging.WARNING, **fields)
    except Exception:  # noqa: BLE001, S110 - a logging fault must never stop the monitor
        pass


# A check older than this is shown as `stale` on the admin health page, never as `up` (H-1).
STALE_AFTER_S = 600.0
AUTOSTART_ENV = "CLINIC_ENDPOINT_MONITOR_AUTOSTART"

_PROCESS_MONITOR: EndpointMonitor | None = None
_PROCESS_MONITOR_LOCK = threading.Lock()


def process_monitor() -> EndpointMonitor:
    """The ONE monitor of this process, for all three shared endpoints (H-1, 2026-12-21).

    Every consumer (patient chat, voice, staff-message guard, clinician Q&A) reads this monitor,
    so the admin health page shows the same check that gates the calls. Created on first use; the
    periodic check starts at app startup (`autostart_process_monitor`) or on first use."""
    global _PROCESS_MONITOR
    with _PROCESS_MONITOR_LOCK:
        if _PROCESS_MONITOR is None:
            _PROCESS_MONITOR = EndpointMonitor((CHAT, EMBED, RERANK))
        return _PROCESS_MONITOR


def autostart_enabled() -> bool:
    """On only where the deployment sets it (deploy/compose.yaml: backend and voice). Unit tests
    leave it unset, so they never start a thread that would contact the endpoints."""
    return os.environ.get(AUTOSTART_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def autostart_process_monitor() -> EndpointMonitor | None:
    """Called from the app lifespan: start the periodic check now, without blocking startup."""
    if not autostart_enabled():
        return None
    mon = process_monitor()
    mon.start(wait=False)
    return mon


class EndpointMonitor:
    def __init__(
        self,
        endpoints: Sequence[SharedEndpoint] = (CHAT, EMBED, RERANK),
        *,
        fetch: Fetch = _fetch_json,
        timeout_s: float = 2.0,
        interval_s: float = 180.0,
    ) -> None:
        if interval_s <= 0 or timeout_s <= 0:
            raise ValueError("interval_s and timeout_s must be > 0")
        self.endpoints = {e.name: e for e in endpoints}
        self._fetch, self.timeout_s, self.interval_s = fetch, timeout_s, interval_s
        self._lock = threading.Lock()
        self._status = {
            n: EndpointStatus(n, UNKNOWN, "not_checked", e.base_url(), None, None, None, None)
            for n, e in self.endpoints.items()
        }
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.loop_errors = 0  # rounds that raised (logged; the loop kept running)
        with _MONITORS_LOCK:
            _MONITORS.add(self)

    def check(self, name: str) -> EndpointStatus:
        e = self.endpoints[name]
        base = e.default_url
        served = root = version = None
        try:
            base = e.base_url()
            data = self._fetch(base + "/v1/models", self.timeout_s)["data"]
            served = data[0].get("id") if len(data) == 1 else None
            root = data[0].get("root") if len(data) == 1 else None
            version = self._fetch(base + "/version", self.timeout_s).get("version")
            if len(data) != 1:
                reason = "model_count"
            elif served != e.served_id:
                reason = "model_mismatch"
            elif root not in (exp := e.expected())[0]:
                reason = "root_mismatch"
            elif version != exp[1]:
                reason = "version_mismatch"
            else:
                reason = "ok"
        except Exception:  # noqa: BLE001 - any fetch/parse fault = unavailable
            reason = "unreachable"
        st = EndpointStatus(
            name,
            AVAILABLE if reason == "ok" else UNAVAILABLE,
            reason,
            base,
            served,
            root,
            version,
            dt.datetime.now(dt.UTC),
        )
        with self._lock:
            prev = self._status.get(name)
            self._status[name] = st
        if prev is None or prev.state != st.state or prev.reason != st.reason:
            _log(
                "model.endpoint.state",
                endpoint_code=name,
                state_code=st.state,
                reason_code=st.reason,
            )
        return st

    def check_all(self) -> dict[str, EndpointStatus]:
        return {n: self.check(n) for n in self.endpoints}

    def status(self, name: str) -> EndpointStatus:
        with self._lock:
            return self._status[name]

    def available(self, name: str) -> bool:
        return self.status(name).state == AVAILABLE

    # Background re-check: a check at once, then every interval_s, for the life of the process.
    def start(self, *, wait: bool = True) -> None:
        """Start the periodic check (idempotent). `wait=True` (default) runs the first check in
        the caller's thread; `wait=False` runs it on the monitor thread, so startup never blocks
        on DGX-4 (the status stays `unknown` = unavailable until that first check finishes)."""
        if wait:
            self._safe_check_all()
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(
                target=self._loop, args=(not wait,), name="endpoint-monitor", daemon=True
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def running(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive() and not self._stop.is_set()

    def _safe_check_all(self) -> None:
        """One round of checks that never raises: a fault is logged and the loop goes on (H-1).
        `check()` already turns fetch faults into `unreachable`; this also covers anything else."""
        try:
            self.check_all()
        except Exception as exc:  # noqa: BLE001 - the periodic check must survive any fault
            self.loop_errors += 1
            _log("model.monitor.error", error_code=type(exc).__name__)

    def _loop(self, check_first: bool = False) -> None:
        if check_first:
            self._safe_check_all()
        while not self._stop.wait(self.interval_s):
            self._safe_check_all()


@dataclass
class _StampingRecorder:
    """Adds the observed endpoint identity to every record before the real recorder sees it."""

    inner: CallRecorder
    status: Callable[[], EndpointStatus]

    def record(self, rec: ModelCallRecord) -> None:
        st = self.status()
        self.inner.record(
            replace(
                rec,
                endpoint=st.endpoint,
                served_name=st.observed_served_id or rec.served_name,
                server_version=st.observed_version or "",
            )
        )


class SharedModelClient:
    """Chat client for a shared endpoint, gated on the monitor's identity check."""

    def __init__(
        self,
        endpoint: SharedEndpoint,
        monitor: EndpointMonitor,
        recorder: CallRecorder,
        *,
        limiter: RequestLimiter | None = None,
        **client_kwargs,
    ) -> None:
        """`limiter`: the endpoint's client-side limiter (H18-C5); default the process-wide
        one for this endpoint (`limiter_for`), configured from the environment."""
        self.endpoint, self.monitor, self.recorder = endpoint, monitor, recorder
        self.limiter = limiter if limiter is not None else limiter_for(endpoint.name)
        self._stamp = _StampingRecorder(recorder, lambda: monitor.status(endpoint.name))
        self.client = ModelClient(
            endpoint.as_served_model(), self._stamp, base_url=endpoint.base_url(), **client_kwargs
        )

    def chat(
        self,
        messages: Sequence[dict],
        *,
        prompt_version: str,
        max_tokens: int,
        stop: Sequence[str] | None = None,
        temperature: float = 0.0,
        response_format: dict | None = None,
        seed: int | None = None,
        priority: str = OTHER,
        channel: str = "chat",
        purpose: str | None = None,
    ) -> ModelResult:
        """`priority`: `safety` (red-flag classifier, inbound guard B) or `other`. `channel`
        selects the queue-wait limit of a safety call (voice shorter than chat). The time spent
        queued counts toward this call's deadline (H18-C5). `purpose` "understanding" has its own
        per-attempt timeout (ADR 0041 §7)."""
        if not prompt_version or not prompt_version.strip():
            raise ValueError("prompt_version is required for every model call (rule 4)")
        st = self.monitor.status(self.endpoint.name)
        if st.state != AVAILABLE:
            self._record_unsent(prompt_version, "endpoint_unavailable", st.reason, 0.0)
            raise ModelUnavailable(f"{self.endpoint.name}: endpoint unavailable ({st.reason})")
        deadline = self.client.deadline_s
        max_wait = min(self.limiter.config.max_wait(priority, channel), deadline)
        t0 = time.monotonic()
        try:
            waited = self.limiter.acquire(priority, max_wait)
        except LimiterRejected as exc:
            self._record_unsent(
                prompt_version, exc.outcome, f"{priority}/{channel}", time.monotonic() - t0
            )
            raise ModelUnavailable(f"{self.endpoint.name}: {exc.outcome} ({exc})") from exc
        try:
            budget = deadline - waited
            if budget <= 0:  # nothing left after the queue: fail without touching the breaker
                self._record_unsent(
                    prompt_version, "queue_timeout", f"{priority}/{channel}", waited
                )
                raise ModelUnavailable(f"{self.endpoint.name}: queue_timeout (budget spent)")
            return self.client.chat(
                messages,
                prompt_version=prompt_version,
                max_tokens=max_tokens,
                stop=stop,
                temperature=temperature,
                response_format=response_format,
                seed=seed,
                budget_s=budget,
                timeout_s=self.limiter.config.attempt_timeout(priority, channel, purpose),
            )
        finally:
            self.limiter.release()

    def _record_unsent(self, prompt_version: str, outcome: str, reason: str, secs: float) -> None:
        """A call that never reached the server still leaves a record (rule 4)."""
        m = self.client.model
        self._stamp.record(
            ModelCallRecord(
                call_id=f"{outcome}-{time.time_ns()}",
                service=m.service,
                model_id=m.model_id,
                revision=m.revision,
                served_name=m.served_name,
                prompt_version=prompt_version,
                started_at=dt.datetime.now(dt.UTC),
                latency_ms=round(secs * 1000, 2),
                attempts=0,
                outcome=outcome,
                input_sha256="",
                output_sha256=None,
                reason=reason,
            )
        )


# ------------------------------------------------------------------ degradation (ADR 0016 §5)

LLM_DOWN_NOTICE = (
    "AI assistance is temporarily unavailable. Booking, the keypad menu, the callback queue and "
    "transfer to a person still work; messages go to the front desk."
)
SEARCH_UNAVAILABLE = (
    "Search unavailable: the record search service is down. Open the chart directly."
)


@dataclass(frozen=True)
class Capabilities:
    # Never depend on a model endpoint (CLAUDE.md rule 1 "front desk is never unreachable").
    redflag_rules: bool
    web_booking: bool
    dtmf_menu: bool
    human_transfer: bool
    callback_queue: bool
    # Depend on the shared chat LLM.
    llm_features: bool
    intent_classifier: bool
    redflag_classifier: bool  # down -> free text counts as a red flag (rule 2), goes to staff
    patient_non_template_output: bool  # ALWAYS False: no runtime model guard (ADR 0016 §6)
    # Depend on embed + rerank.
    clinician_search: bool
    notices: tuple[str, ...]


def capabilities(
    monitor: EndpointMonitor, breakers: dict[str, object] | None = None
) -> Capabilities:
    """Degradation table. An endpoint counts as up only if its identity check passed AND its
    circuit breaker (if given) is not open."""

    def up(name: str) -> bool:
        br = (breakers or {}).get(name)
        return monitor.available(name) and (br is None or getattr(br, "state", "") != "open")

    chat_up = up("chat")
    search_up = up("embed") and up("rerank")
    notices = []
    if not chat_up:
        notices.append(LLM_DOWN_NOTICE)
    if not search_up:
        notices.append(SEARCH_UNAVAILABLE)
    return Capabilities(
        redflag_rules=True,
        web_booking=True,
        dtmf_menu=True,
        human_transfer=True,
        callback_queue=True,
        llm_features=chat_up,
        intent_classifier=chat_up,
        redflag_classifier=chat_up,
        patient_non_template_output=False,
        clinician_search=search_up,
        notices=tuple(notices),
    )
