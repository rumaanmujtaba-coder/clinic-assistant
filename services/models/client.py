"""OpenAI-compatible chat client for clinic-llm / clinic-guard (ADR 0015).

- per-attempt timeout; bounded retries (connection errors, timeouts, 5xx/429) with backoff, all
  within an overall deadline;
- circuit breaker per client; while open, calls fail at once with `ModelUnavailable`;
- a `ModelCallRecord` for EVERY call (success or failure) to the injected recorder. It carries the
  model id and pinned revision, the served model the server reported, the prompt version, and
  sha256 of input and output, never the text itself (H11-C6). A recorder failure fails the call
  (no record, no result; CLAUDE.md rule 4).
- the server's reported model name must equal the expected served name, otherwise the result is
  refused (a wrong model behind the port is a fault, not an answer).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import http.client
import json
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from services.models.breaker import CircuitBreaker
from services.models.registry import ServedModel

# Fixed sampling seed for the safety calls (red-flag classifier, guard B); with temperature 0
# (greedy) the seed only matters if the server samples; recorded for determinism (ADR 0018 §12).
SAFETY_SEED = 20261207


class ModelUnavailable(RuntimeError):
    """The model could not produce a usable answer (timeout, breaker open, error, bad reply)."""


class TransportError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class Transport(Protocol):
    def post_json(self, url: str, body: dict, timeout_s: float) -> dict: ...


class UrllibTransport:
    """Standard-library HTTP transport. Only ever pointed at clinic-internal / 127.0.0.1."""

    def post_json(self, url: str, body: dict, timeout_s: float) -> dict:
        req = urllib.request.Request(  # noqa: S310 - URL comes from the served-model registry
            url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as r:  # noqa: S310
                return json.loads(r.read())
        except urllib.error.HTTPError as exc:
            retry = exc.code >= 500 or exc.code == 429
            raise TransportError(f"http {exc.code}", retryable=retry) from None
        except (TimeoutError, urllib.error.URLError, ConnectionError, OSError) as exc:
            raise TransportError(type(exc).__name__, retryable=True) from None
        except http.client.HTTPException as exc:  # e.g. IncompleteRead: upstream cut mid-reply
            raise TransportError(type(exc).__name__, retryable=True) from None
        except ValueError:
            raise TransportError("invalid json", retryable=False) from None


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ModelCallRecord:
    call_id: str
    service: str
    model_id: str  # repo@revision (manifest pin)
    revision: str
    served_name: str
    prompt_version: str
    started_at: dt.datetime
    latency_ms: float
    attempts: int
    outcome: str  # ok | timeout | error | breaker_open | bad_reply | endpoint_unavailable |
    # queue_full | queue_timeout (client-side limiter, never sent; H18-C5)
    input_sha256: str
    output_sha256: str | None
    reason: str = ""
    # Shared endpoints (ADR 0016): base URL and the vLLM version observed by the identity check.
    endpoint: str = ""
    server_version: str = ""


class CallRecorder(Protocol):
    def record(self, rec: ModelCallRecord) -> None: ...  # raises on failure


@dataclass
class InMemoryRecorder:
    rows: list[ModelCallRecord] = field(default_factory=list)

    def record(self, rec: ModelCallRecord) -> None:
        self.rows.append(rec)


@dataclass(frozen=True)
class ModelResult:
    text: str
    finish_reason: str | None
    record: ModelCallRecord


class ModelClient:
    def __init__(
        self,
        model: ServedModel,
        recorder: CallRecorder,
        *,
        transport: Transport | None = None,
        base_url: str | None = None,
        timeout_s: float = 2.0,
        retries: int = 1,
        deadline_s: float = 5.0,
        backoff_s: float = 0.05,
        breaker: CircuitBreaker | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if retries < 0 or timeout_s <= 0 or deadline_s <= 0:
            raise ValueError("bad timeout/retry settings")
        self.model = model
        self.recorder = recorder
        self.transport = transport or UrllibTransport()
        self.url = (base_url or model.base_url()).rstrip("/") + "/v1/chat/completions"
        self.timeout_s, self.retries, self.deadline_s = timeout_s, retries, deadline_s
        self.backoff_s = backoff_s
        self.breaker = breaker or CircuitBreaker()
        self._clock, self._sleep = clock, sleep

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
        budget_s: float | None = None,
        timeout_s: float | None = None,
        priority: str | None = None,  # used by SharedModelClient's limiter; ignored here
        channel: str | None = None,  # idem
        purpose: str | None = None,  # idem
    ) -> ModelResult:
        """`budget_s` (optional) shortens the overall deadline for this call, e.g. by the time
        it already spent in a client-side queue (H18-C5). `timeout_s` (optional) overrides the
        per-attempt timeout for this call (chat-channel safety calls, owner 2026-12-07)."""
        if timeout_s is not None and timeout_s <= 0:
            raise ValueError("timeout_s must be > 0")
        attempt_timeout = self.timeout_s if timeout_s is None else timeout_s
        if not prompt_version or not prompt_version.strip():
            raise ValueError("prompt_version is required for every model call (rule 4)")
        deadline_s = self.deadline_s if budget_s is None else min(self.deadline_s, budget_s)
        body: dict = {
            "model": self.model.served_name,
            "messages": list(messages),
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if stop:
            body["stop"] = list(stop)
        if seed is not None:
            body["seed"] = seed  # vLLM per-request sampling seed (determinism, ADR 0018 §12)
        if response_format is not None:
            body["response_format"] = response_format  # structured output (vLLM guided decoding)
        input_hash = sha256(json.dumps(body["messages"], ensure_ascii=False, sort_keys=True))
        started = dt.datetime.now(dt.UTC)
        t0 = self._clock()
        attempts, outcome, reason, text, finish = 0, "error", "", None, None

        if not self.breaker.allow():
            outcome, reason = "breaker_open", "circuit open"
        else:
            while True:
                attempts += 1
                remaining = deadline_s - (self._clock() - t0)
                if remaining <= 0:
                    outcome, reason = "timeout", "deadline"
                    break
                try:
                    payload = self.transport.post_json(
                        self.url, body, min(attempt_timeout, remaining)
                    )
                    text, finish = self._parse(payload)
                    outcome = "ok"
                    break
                except TransportError as exc:
                    reason = str(exc)
                    outcome = "timeout" if "Timeout" in reason else "error"
                    if not exc.retryable or attempts > self.retries:
                        break
                    self._sleep(self.backoff_s * attempts)
                except ModelUnavailable as exc:
                    outcome, reason = "bad_reply", str(exc)
                    break
                except Exception as exc:  # noqa: BLE001 - H-1: any other fault is a failure
                    # Without this, an unexpected exception skipped breaker.success()/failure():
                    # a half-open breaker kept its trial "in flight" forever and never closed
                    # again (every call `breaker_open` until a restart), and no record was kept.
                    outcome, reason = "error", type(exc).__name__
                    break
            if outcome == "ok":
                self.breaker.success()
            else:
                self.breaker.failure()

        rec = ModelCallRecord(
            call_id=str(uuid.uuid4()),
            service=self.model.service,
            model_id=self.model.model_id,
            revision=self.model.revision,
            served_name=self.model.served_name,
            prompt_version=prompt_version,
            started_at=started,
            latency_ms=round((self._clock() - t0) * 1000, 2),
            attempts=attempts,
            outcome=outcome,
            input_sha256=input_hash,
            output_sha256=sha256(text) if text is not None else None,
            reason=reason,
        )
        self.recorder.record(rec)  # raises -> no result without a record
        if outcome != "ok" or text is None:
            raise ModelUnavailable(f"{self.model.service}: {outcome} ({reason})")
        return ModelResult(text=text, finish_reason=finish, record=rec)

    def _parse(self, payload: dict) -> tuple[str, str | None]:
        try:
            if payload.get("model") != self.model.served_name:
                raise ModelUnavailable("served model name mismatch")
            choice = payload["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelUnavailable("malformed reply") from exc
        if not isinstance(text, str):
            raise ModelUnavailable("no text in reply")
        return text, choice.get("finish_reason")
