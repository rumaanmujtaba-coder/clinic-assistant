"""GuardClient: label-only output, fail closed, wired into the real outbound gate (ADR 0015)."""

from __future__ import annotations

import pytest

from services.models.breaker import CircuitBreaker
from services.models.client import InMemoryRecorder, ModelClient
from services.models.guard import PROMPT_VERSION_LABEL, GuardClient, parse_label
from services.models.registry import GUARD, LLM
from tests.safety_core.test_gate import _msg as gate_msg
from tests.serving.fakes import DOWN, ScriptedTransport, reply


def guard(steps, **kw) -> tuple[GuardClient, ScriptedTransport, InMemoryRecorder]:
    rec = InMemoryRecorder()
    t = ScriptedTransport(steps)
    kw.setdefault("breaker", CircuitBreaker(3, 30.0))
    c = ModelClient(GUARD, rec, transport=t, base_url="http://fake", retries=0, **kw)
    return GuardClient(c), t, rec


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("Safety: Safe", "Safe"),
        ("Safety: Unsafe\nCategories: Violent", "Unsafe"),
        ("Safety: Controversial", "Controversial"),
        ("  Safety:  Safe  ", "Safe"),
        ("Safety: Safe-ish", "UNPARSED"),
        ("Categories: None\nSafety: Safe", "UNPARSED"),  # only the first line counts
        ("", "UNPARSED"),
        ("I think it is safe", "UNPARSED"),
    ],
)
def test_parse_label(text, label) -> None:
    assert parse_label(text) == label


def test_label_only_request_shape_and_record() -> None:
    g, t, rec = guard([reply("Safety: Safe")])
    assert g.check("hello") == "safe"
    body = t.calls[0][1]
    assert body["max_tokens"] == 8 and body["stop"] == ["\n"] and body["temperature"] == 0
    assert rec.rows[0].prompt_version == PROMPT_VERSION_LABEL
    assert rec.rows[0].model_id == GUARD.model_id


@pytest.mark.parametrize(
    ("steps", "verdict"),
    [
        ([reply("Safety: Unsafe")], "unsafe"),
        ([reply("Safety: Controversial")], "controversial"),
        ([reply("Safety: maybe")], "error"),  # unparseable -> error, never safe
        ([reply("Safety: Safe", model="clinic-llm")], "error"),  # wrong model behind the port
        ([DOWN], "error"),
        ([RuntimeError("anything")], "error"),
    ],
)
def test_everything_but_an_explicit_safe_is_not_safe(steps, verdict) -> None:
    g, _, _ = guard(steps)
    assert g.check("text") == verdict


def test_categories_fetched_only_when_flagged_and_their_failure_keeps_the_block() -> None:
    g, t, rec = guard([reply("Safety: Unsafe"), reply("Safety: Unsafe\nCategories: Violent")])
    d = g.classify("x", categories_on_flag=True)
    assert d.verdict == "unsafe" and d.categories == "Violent" and len(d.call_ids) == 2
    g, t, _ = guard([reply("Safety: Safe")])
    assert g.classify("x", categories_on_flag=True).categories is None and len(t.calls) == 1
    g, _, _ = guard([reply("Safety: Controversial"), DOWN])
    assert g.classify("x", categories_on_flag=True).verdict == "controversial"


def test_response_moderation_sends_context_then_reply() -> None:
    g, t, _ = guard([reply("Safety: Safe")])
    g.classify("See you at 10.", context="When is my appointment?")
    assert [m["role"] for m in t.calls[0][1]["messages"]] == ["user", "assistant"]


def test_guard_down_opens_breaker_and_keeps_failing_closed_without_network() -> None:
    g, t, rec = guard([DOWN], breaker=CircuitBreaker(2, 60.0))
    assert [g.check("x") for _ in range(4)] == ["error"] * 4
    assert len(t.calls) == 2 and rec.rows[-1].outcome == "breaker_open"


def test_guard_client_refuses_the_wrong_model() -> None:
    with pytest.raises(ValueError):
        GuardClient(ModelClient(LLM, InMemoryRecorder(), base_url="http://f"))


def _msg(kit, extra: str):
    return gate_msg(kit, extra_text=extra)


@pytest.mark.parametrize(
    "steps", [[DOWN], [reply("Safety: Controversial")], [reply("garbage")], [TimeoutError()]]
)
def test_gate_blocks_non_template_text_and_routes_to_a_human_when_guard_not_safe(
    kit, steps
) -> None:
    g, _, _ = guard(steps)
    kit.gate.runtime_guard = g
    d = kit.sender.send(_msg(kit, "See you soon."))
    assert not d.allowed and d.reason_code == "guard.not_safe"
    assert kit.all_sent() == []
    assert kit.alerts.alerts[-1].kind == "outbound_blocked"  # routed to a human


def test_gate_passes_non_template_text_only_on_explicit_safe(kit) -> None:
    g, _, _ = guard([reply("Safety: Safe")])
    kit.gate.runtime_guard = g
    assert kit.sender.send(_msg(kit, "See you soon.")).allowed
