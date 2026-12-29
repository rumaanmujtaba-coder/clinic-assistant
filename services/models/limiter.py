"""Client-side request limiter for a shared model endpoint (H18-C5; ADR 0020 §8).

The shared chat server decodes at most 4 requests at once (`--max-num-seqs 4`, ADR 0020 §2);
more requests queue on the server, where our 2 s per-attempt timeout expires, the circuit
breaker opens and every later call fast-fails (ADR 0018 §7.3). This limiter keeps our own
requests to at most `max_in_flight` (default 4, matching the server) and holds the rest in a
short client-side queue, where:

- **Safety calls go first.** Priority `safety` (red-flag classifier, inbound guard B) is always
  granted a free slot before any queued `other` request (intent, staff features, approval
  batches). FIFO within a priority. A safety call that finds the queue full evicts the newest
  queued `other` request (which fails at once with `queue_full`); it is rejected only if the
  queue is full of safety calls.
- **Waiting is bounded and fails safe.** A queued call waits at most its `max_wait_s` (the
  caller's per-channel limit: chat longer than voice) and never past the caller's deadline;
  then it raises `QueueTimeout` and the caller fails closed (classifier → uncertainty → hand-off
  + staff alert; guard B → hand-off). The queue wait counts toward the caller's timeout budget.
- **Queue faults never trip the breaker.** A call that never reached the server says nothing
  about the server's health, so it is not counted as a breaker failure.

One limiter per endpoint per process (`limiter_for`). The backend runs one worker process; if
that changes, the per-process limit must be divided between workers (ADR 0020 §8).
Configuration (environment, `deploy/.env`): CLINIC_LLM_MAX_IN_FLIGHT, CLINIC_LLM_QUEUE_MAX,
CLINIC_SAFETY_WAIT_CHAT_S (chat, web, SMS), CLINIC_SAFETY_WAIT_VOICE_S, CLINIC_LLM_WAIT_OTHER_S,
CLINIC_SAFETY_TIMEOUT_CHAT_S (per-attempt timeout of a chat/web/SMS safety call; voice keeps 2 s).
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

SAFETY, OTHER = "safety", "other"
UNDERSTANDING = "understanding"  # `purpose` of the one understanding call per turn (ADR 0040)
_RANK = {SAFETY: 0, OTHER: 1}


class LimiterRejected(RuntimeError):
    """The request was not sent: the client-side queue was full or the wait limit passed."""

    outcome = "queue_rejected"


class QueueFull(LimiterRejected):
    outcome = "queue_full"


def is_queue_full(exc: BaseException | None) -> bool:
    """True if `exc` is, or was caused by, a client-queue rejection for capacity (`QueueFull`,
    incl. eviction by a safety call). Used only to give capacity hand-offs their own reason code
    (owner 2026-12-08, ADR 0028): the hand-off itself is unchanged (fail closed, rule 2)."""
    seen: set[int] = set()
    e = exc
    while e is not None and id(e) not in seen:
        if isinstance(e, QueueFull) or "queue_full" in str(e):
            return True
        seen.add(id(e))
        e = e.__cause__ or e.__context__
    return False


class QueueTimeout(LimiterRejected):
    outcome = "queue_timeout"


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    return float(raw) if raw else default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


@dataclass(frozen=True)
class LimiterConfig:
    max_in_flight: int = 4  # = the shared server's max-num-seqs (ADR 0020 §2)
    max_queue: int = 16
    safety_wait_chat_s: float = 3.0  # chat, web, SMS: a person is reading; a few seconds is fine
    safety_wait_voice_s: float = 1.0  # voice: the caller is waiting in silence (1.2 s p95 target)
    other_wait_s: float = 1.0
    # Per-attempt server timeout of a SAFETY call (red-flag classifier, guard B). Chat, web and
    # SMS 4 s (owner decision 2026-12-07, ADR 0018 §11: v4/v5 symptom lists exceeded 2 s);
    # voice None = the client default (2 s), unchanged. Inside the 5 s overall deadline.
    safety_timeout_chat_s: float = 4.0
    safety_timeout_voice_s: float | None = None
    # Per-attempt timeout of the UNDERSTANDING call only (owner decision 2026-12-29, ADR 0041
    # §7), every channel, inside the same 5 s deadline. No other call uses it.
    understanding_timeout_s: float = 4.0

    def __post_init__(self) -> None:
        if self.max_in_flight < 1 or self.max_queue < 0:
            raise ValueError("max_in_flight >= 1 and max_queue >= 0 required")
        if self.safety_timeout_chat_s <= 0 or (
            self.safety_timeout_voice_s is not None and self.safety_timeout_voice_s <= 0
        ):
            raise ValueError("safety attempt timeouts must be > 0")
        if self.understanding_timeout_s <= 0:
            raise ValueError("understanding attempt timeout must be > 0")
        if min(self.safety_wait_chat_s, self.safety_wait_voice_s, self.other_wait_s) < 0:
            raise ValueError("wait limits must be >= 0")

    @classmethod
    def from_env(cls) -> LimiterConfig:
        d = cls()
        return cls(
            max_in_flight=_env_int("CLINIC_LLM_MAX_IN_FLIGHT", d.max_in_flight),
            max_queue=_env_int("CLINIC_LLM_QUEUE_MAX", d.max_queue),
            safety_wait_chat_s=_env_float("CLINIC_SAFETY_WAIT_CHAT_S", d.safety_wait_chat_s),
            safety_wait_voice_s=_env_float("CLINIC_SAFETY_WAIT_VOICE_S", d.safety_wait_voice_s),
            other_wait_s=_env_float("CLINIC_LLM_WAIT_OTHER_S", d.other_wait_s),
            safety_timeout_chat_s=_env_float(
                "CLINIC_SAFETY_TIMEOUT_CHAT_S", d.safety_timeout_chat_s
            ),
        )

    def attempt_timeout(
        self, priority: str, channel: str, purpose: str | None = None
    ) -> float | None:
        """Per-attempt timeout for this call, or None for the client default. A safety call keeps
        its own limits whatever its `purpose`."""
        if priority == SAFETY:
            return self.safety_timeout_voice_s if channel == "voice" else self.safety_timeout_chat_s
        return self.understanding_timeout_s if purpose == UNDERSTANDING else None

    def max_wait(self, priority: str, channel: str) -> float:
        if priority == SAFETY:
            return self.safety_wait_voice_s if channel == "voice" else self.safety_wait_chat_s
        return self.other_wait_s


@dataclass
class _Waiter:
    rank: int
    seq: int
    event: threading.Event = field(default_factory=threading.Event)
    granted: bool = False
    evicted: bool = False


class RequestLimiter:
    def __init__(
        self, config: LimiterConfig | None = None, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.config = config or LimiterConfig()
        self._clock = clock
        self._lock = threading.Lock()
        self._in_flight = 0
        self._queue: list[_Waiter] = []  # kept sorted by (rank, seq)
        self._seq = 0
        self.peak_in_flight = 0  # observability / tests
        # Rejections since process start (admin dashboard, Phase 13): counts only.
        self.rejected = {"queue_full": 0, "queue_timeout": 0}

    def stats(self) -> dict[str, int]:
        """Read-only counters for the admin dashboard: no request content, no timing per call."""
        with self._lock:
            return {
                "in_flight": self._in_flight,
                "queued": len(self._queue),
                "max_in_flight": self.config.max_in_flight,
                "max_queue": self.config.max_queue,
                "peak_in_flight": self.peak_in_flight,
                "rejected_queue_full": self.rejected["queue_full"],
                "rejected_queue_timeout": self.rejected["queue_timeout"],
            }

    @property
    def in_flight(self) -> int:
        with self._lock:
            return self._in_flight

    @property
    def queued(self) -> int:
        with self._lock:
            return len(self._queue)

    def acquire(self, priority: str, max_wait_s: float) -> float:
        """Take a slot; returns the seconds spent queued. Raises QueueFull / QueueTimeout."""
        rank = _RANK[priority]  # KeyError for an unknown priority: a bug, not a fallback
        t0 = self._clock()
        with self._lock:
            if self._in_flight < self.config.max_in_flight and not self._queue:
                self._take()
                return 0.0
            if len(self._queue) >= self.config.max_queue:
                victim = next((w for w in reversed(self._queue) if w.rank > rank), None)
                if victim is None:
                    self.rejected["queue_full"] += 1
                    raise QueueFull(f"client queue full ({self.config.max_queue})")
                self._queue.remove(victim)
                victim.evicted = True
                victim.event.set()
            self._seq += 1
            w = _Waiter(rank, self._seq)
            self._queue.append(w)
            self._queue.sort(key=lambda x: (x.rank, x.seq))
        w.event.wait(max(0.0, max_wait_s))
        with self._lock:
            if w.granted:
                return self._clock() - t0
            if w in self._queue:
                self._queue.remove(w)
            self.rejected["queue_full" if w.evicted else "queue_timeout"] += 1
        if w.evicted:
            raise QueueFull("evicted by a safety call (client queue full)")
        raise QueueTimeout(f"no slot within {max_wait_s:.2f} s")

    def release(self) -> None:
        with self._lock:
            if self._queue:
                w = self._queue.pop(0)  # highest priority, oldest: the slot passes to it
                w.granted = True
                w.event.set()
            else:
                self._in_flight = max(0, self._in_flight - 1)

    @contextmanager
    def slot(self, priority: str, max_wait_s: float) -> Iterator[float]:
        waited = self.acquire(priority, max_wait_s)
        try:
            yield waited
        finally:
            self.release()

    def _take(self) -> None:
        self._in_flight += 1
        self.peak_in_flight = max(self.peak_in_flight, self._in_flight)


_LIMITERS: dict[str, RequestLimiter] = {}
_LIMITERS_LOCK = threading.Lock()


def existing_limiters() -> dict[str, RequestLimiter]:
    """The limiters created so far in this process (never creates one)."""
    with _LIMITERS_LOCK:
        return dict(_LIMITERS)


def limiter_for(endpoint_name: str) -> RequestLimiter:
    """The process-wide limiter of one shared endpoint (configuration read once, from env)."""
    with _LIMITERS_LOCK:
        if endpoint_name not in _LIMITERS:
            _LIMITERS[endpoint_name] = RequestLimiter(LimiterConfig.from_env())
        return _LIMITERS[endpoint_name]
