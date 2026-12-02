"""services/models client: timeouts, retries, circuit breaker, call records (ADR 0015)."""

from __future__ import annotations

import pytest

from services.models.breaker import CLOSED, HALF_OPEN, OPEN, CircuitBreaker
from services.models.client import (
    InMemoryRecorder,
    ModelClient,
    ModelUnavailable,
    TransportError,
)
from services.models.registry import GUARD, LLM
from tests.serving.fakes import DOWN, Clock, ScriptedTransport, reply

PV = "test-prompt-v1"


def make(steps, *, model=LLM, retries=1, threshold=3, timeout_s=2.0, deadline_s=5.0):
    clock = Clock()
    rec = InMemoryRecorder()
    t = ScriptedTransport(steps, clock)
    c = ModelClient(
        model,
        rec,
        transport=t,
        base_url="http://fake",
        timeout_s=timeout_s,
        retries=retries,
        deadline_s=deadline_s,
        breaker=CircuitBreaker(threshold, 10.0, clock=clock),
        clock=clock,
        sleep=clock.sleep,
    )
    return c, t, rec, clock


def test_ok_call_records_model_id_revision_prompt_version_and_hashes_not_text() -> None:
    c, t, rec, _ = make([reply("hello", model="clinic-llm")])
    res = c.chat([{"role": "user", "content": "secret text"}], prompt_version=PV, max_tokens=4)
    assert res.text == "hello"
    (r,) = rec.rows
    assert r.outcome == "ok" and r.attempts == 1
    assert r.model_id == f"{LLM.repo_id}@{LLM.revision}" and r.revision == LLM.revision
    assert r.prompt_version == PV and r.served_name == "clinic-llm"
    assert len(r.input_sha256) == 64 and len(r.output_sha256) == 64
    assert "secret" not in repr(r) and "hello" not in repr(r)
    assert t.calls[0][1]["model"] == "clinic-llm"


def test_prompt_version_is_required() -> None:
    c, t, rec, _ = make([reply("x", model="clinic-llm")])
    with pytest.raises(ValueError, match="prompt_version"):
        c.chat([{"role": "user", "content": "q"}], prompt_version=" ", max_tokens=4)
    assert t.calls == []


def test_timeout_is_retried_then_succeeds() -> None:
    c, t, rec, _ = make([("slow", 3.0, None), reply("ok", model="clinic-llm")])
    assert c.chat([{"role": "user", "content": "q"}], prompt_version=PV, max_tokens=4).text == "ok"
    assert rec.rows[0].attempts == 2 and len(t.calls) == 2
    assert t.calls[0][2] == 2.0  # per-attempt timeout passed to the transport


def test_retries_exhausted_raise_and_are_recorded() -> None:
    c, t, rec, _ = make([("slow", 9.0, None)], retries=2, deadline_s=60)
    with pytest.raises(ModelUnavailable, match="timeout"):
        c.chat([{"role": "user", "content": "q"}], prompt_version=PV, max_tokens=4)
    assert len(t.calls) == 3 and rec.rows[-1].outcome == "timeout"
    assert rec.rows[-1].output_sha256 is None


def test_overall_deadline_caps_the_attempt_timeout() -> None:
    c, t, rec, _ = make([("slow", 9.0, None)], retries=5, timeout_s=2.0, deadline_s=3.0)
    with pytest.raises(ModelUnavailable):
        c.chat([{"role": "user", "content": "q"}], prompt_version=PV, max_tokens=4)
    assert [round(x[2], 2) for x in t.calls] == [2.0, 0.95]  # 3.0 - 2.0 - 0.05 backoff


def test_non_retryable_http_error_is_not_retried() -> None:
    c, t, rec, _ = make([TransportError("http 400", retryable=False)], retries=3)
    with pytest.raises(ModelUnavailable):
        c.chat([{"role": "user", "content": "q"}], prompt_version=PV, max_tokens=4)
    assert len(t.calls) == 1 and rec.rows[-1].outcome == "error"


@pytest.mark.parametrize(
    "payload",
    [
        reply("x", model="some-other-model"),  # wrong model behind the port
        {"model": "clinic-llm", "choices": []},
        {"model": "clinic-llm", "choices": [{"message": {"content": None}}]},
        {"model": "clinic-llm"},
    ],
)
def test_bad_replies_are_refused(payload) -> None:
    c, t, rec, _ = make([payload])
    with pytest.raises(ModelUnavailable):
        c.chat([{"role": "user", "content": "q"}], prompt_version=PV, max_tokens=4)
    assert rec.rows[-1].outcome == "bad_reply"


def test_breaker_opens_after_threshold_and_then_fails_fast_without_network() -> None:
    c, t, rec, clock = make([DOWN], retries=0, threshold=3)
    for _ in range(3):
        with pytest.raises(ModelUnavailable):
            c.chat([{"role": "user", "content": "q"}], prompt_version=PV, max_tokens=4)
    assert c.breaker.state == OPEN and len(t.calls) == 3
    with pytest.raises(ModelUnavailable, match="breaker_open"):
        c.chat([{"role": "user", "content": "q"}], prompt_version=PV, max_tokens=4)
    assert len(t.calls) == 3  # no network call while open
    assert rec.rows[-1].outcome == "breaker_open" and rec.rows[-1].attempts == 0


def test_breaker_half_open_trial_closes_on_success_and_reopens_on_failure() -> None:
    clock = Clock()
    b = CircuitBreaker(1, 10.0, clock=clock)
    b.failure()
    assert b.state == OPEN and not b.allow()
    clock.t = 10.0
    assert b.state == HALF_OPEN
    assert b.allow() and not b.allow()  # exactly one trial
    b.failure()
    assert b.state == OPEN
    clock.t = 20.0
    assert b.allow()
    b.success()
    assert b.state == CLOSED and b.allow()


def test_a_failing_recorder_means_no_result() -> None:
    class Broken:
        def record(self, rec) -> None:
            raise RuntimeError("audit down")

    c = ModelClient(
        GUARD, Broken(), transport=ScriptedTransport([reply("Safety: Safe")]), base_url="http://f"
    )
    with pytest.raises(RuntimeError, match="audit down"):
        c.chat([{"role": "user", "content": "q"}], prompt_version=PV, max_tokens=4)


def test_bad_settings_rejected() -> None:
    with pytest.raises(ValueError):
        CircuitBreaker(0)
    with pytest.raises(ValueError):
        ModelClient(LLM, InMemoryRecorder(), timeout_s=0)
