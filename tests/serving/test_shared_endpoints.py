"""Shared endpoints (ADR 0016): identity pinning, fail-fast when unavailable, audit stamping,
degradation. No network: the monitor's fetch and the client's transport are fakes."""

from __future__ import annotations

import pytest

from services.models.breaker import CircuitBreaker
from services.models.client import InMemoryRecorder, ModelUnavailable, TransportError
from services.models.shared import (
    AVAILABLE,
    CHAT,
    EMBED,
    LLM_DOWN_NOTICE,
    RERANK,
    SEARCH_UNAVAILABLE,
    SHARED,
    UNAVAILABLE,
    EndpointMonitor,
    SharedModelClient,
    capabilities,
)
from tests.serving.fakes import ScriptedTransport, reply


class FakeServers:
    """Answers /v1/models and /version per base URL; `down` raises; overrides change identity."""

    def __init__(self) -> None:
        self.ident = {
            e.base_url(): [e.served_id, e.roots[0], e.vllm_version] for e in SHARED.values()
        }
        self.down: set[str] = set()

    def __call__(self, url: str, timeout_s: float) -> dict:
        base, _, path = (
            url.rpartition("/v1/models")
            if url.endswith("/v1/models")
            else (url.rpartition("/version"))
        )
        if base in self.down:
            raise OSError("connection refused")
        served, root, ver = self.ident[base]
        if url.endswith("/v1/models"):
            return {"data": [{"id": served, "root": root}]}
        return {"version": ver}


DGX4 = "0.23.1rc1.dev1067+g487dfb341"  # discovered on DGX-4 2026-12-04 (ADR 0020)


@pytest.fixture(autouse=True)
def _urls(monkeypatch):
    for e in SHARED.values():
        monkeypatch.delenv(e.url_env, raising=False)
    monkeypatch.delenv("CLINIC_MODEL_PROFILE", raising=False)


def test_expected_identities_are_the_discovered_ones():
    """ADR 0020: served id + root + vLLM version exactly as DGX-4 reported them."""
    assert (CHAT.served_id, CHAT.roots, CHAT.vllm_version) == (
        "qwen-chat",
        ("Qwen/Qwen3-30B-A3B-Instruct-2507-FP8",),
        DGX4,
    )
    assert (EMBED.served_id, EMBED.roots, EMBED.vllm_version) == (
        "qwen-embed",
        ("/home/tmc/Desktop/models/Qwen3-Embedding-0.6B",),
        DGX4,
    )
    assert (RERANK.served_id, RERANK.roots, RERANK.vllm_version) == (
        "qwen-rerank",
        ("/home/tmc/Desktop/models/Qwen3-Reranker-0.6B",),
        DGX4,
    )
    assert all(len(e.revision) == 40 for e in SHARED.values())
    # Defaults are the clinic-egress listeners, never a DGX-4 address (that lives in .env).
    assert [e.default_url for e in (CHAT, EMBED, RERANK)] == [
        "http://172.20.0.1:8103",
        "http://172.20.0.1:8105",
        "http://172.20.0.1:8106",
    ]


def test_unknown_until_checked_then_available():
    srv = FakeServers()
    mon = EndpointMonitor(fetch=srv)
    assert not mon.available("chat")
    st = mon.check("chat")
    assert st.state == AVAILABLE and st.observed_version == DGX4


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        (0, "qwen-other", "model_mismatch"),
        (1, "Qwen/Qwen3-32B", "root_mismatch"),
        (2, "0.28.0", "version_mismatch"),
        (2, "0.27.1", "version_mismatch"),  # the old DGX-3 / our standalone version
        (1, "/models/Qwen3-30B", "root_mismatch"),
    ],
)
def test_identity_drift_marks_unavailable(field, value, reason):
    srv = FakeServers()
    mon = EndpointMonitor(fetch=srv)
    mon.check("chat")
    srv.ident[CHAT.base_url()][field] = value
    st = mon.check("chat")
    assert st.state == UNAVAILABLE and st.reason == reason


def test_unreachable_marks_unavailable_and_recovers():
    srv = FakeServers()
    mon = EndpointMonitor(fetch=srv)
    srv.down.add(EMBED.base_url())
    assert mon.check("embed").reason == "unreachable"
    srv.down.clear()
    assert mon.check("embed").state == AVAILABLE


def test_url_comes_from_env(monkeypatch):
    monkeypatch.setenv("LLM_URL", "http://clinic-egress:8103/")
    assert CHAT.base_url() == "http://clinic-egress:8103"


def _client(mon, rec, transport):
    return SharedModelClient(CHAT, mon, rec, transport=transport, retries=0)


def test_call_record_carries_endpoint_served_id_and_version():
    srv = FakeServers()
    mon = EndpointMonitor(fetch=srv)
    mon.check("chat")
    rec = InMemoryRecorder()
    res = _client(mon, rec, ScriptedTransport([reply("ok", model="qwen-chat")])).chat(
        [{"role": "user", "content": "x"}], prompt_version="p1", max_tokens=4
    )
    r = res.record
    stored = rec.rows[-1]
    assert r.outcome == "ok"
    assert (stored.endpoint, stored.served_name, stored.server_version) == (
        "http://172.20.0.1:8103",
        "qwen-chat",
        DGX4,
    )
    assert stored.model_id.startswith("Qwen/Qwen3-30B-A3B-Instruct-2507-FP8@5a5a7763")


def test_unavailable_endpoint_fails_fast_and_is_recorded():
    srv = FakeServers()
    mon = EndpointMonitor(fetch=srv)
    srv.ident[CHAT.base_url()][2] = "0.99"
    mon.check("chat")
    rec = InMemoryRecorder()
    t = ScriptedTransport([reply("ok", model="qwen-chat")])
    with pytest.raises(ModelUnavailable):
        _client(mon, rec, t).chat(
            [{"role": "user", "content": "x"}], prompt_version="p1", max_tokens=4
        )
    assert t.calls == []  # no request sent to a drifted endpoint
    assert rec.rows[-1].outcome == "endpoint_unavailable"
    assert rec.rows[-1].reason == "version_mismatch"
    assert rec.rows[-1].server_version == "0.99"


def test_wrong_model_in_reply_is_refused_even_when_monitor_passed():
    srv = FakeServers()
    mon = EndpointMonitor(fetch=srv)
    mon.check("chat")
    rec = InMemoryRecorder()
    with pytest.raises(ModelUnavailable):
        _client(mon, rec, ScriptedTransport([reply("ok", model="something-else")])).chat(
            [{"role": "user", "content": "x"}], prompt_version="p1", max_tokens=4
        )
    assert rec.rows[-1].outcome == "bad_reply"


def test_capabilities_all_up():
    srv = FakeServers()
    mon = EndpointMonitor(fetch=srv)
    mon.check_all()
    c = capabilities(mon)
    assert c.llm_features and c.redflag_classifier and c.clinician_search
    assert c.notices == ()
    assert c.patient_non_template_output is False  # never, in this pipeline


@pytest.mark.safety
def test_chat_down_disables_llm_but_front_desk_and_rules_stay():
    srv = FakeServers()
    mon = EndpointMonitor(fetch=srv)
    srv.down.add(CHAT.base_url())
    mon.check_all()
    c = capabilities(mon)
    assert not (c.llm_features or c.intent_classifier or c.redflag_classifier)
    assert c.redflag_rules and c.web_booking and c.dtmf_menu and c.human_transfer
    assert c.callback_queue and c.clinician_search
    assert LLM_DOWN_NOTICE in c.notices
    assert c.patient_non_template_output is False


@pytest.mark.safety
def test_open_breaker_counts_as_down():
    srv = FakeServers()
    mon = EndpointMonitor(fetch=srv)
    mon.check_all()
    br = CircuitBreaker(failure_threshold=1)
    br.failure()
    c = capabilities(mon, {"chat": br})
    assert not c.llm_features and c.web_booking and c.redflag_rules


def test_embed_or_rerank_down_shows_search_unavailable():
    srv = FakeServers()
    mon = EndpointMonitor(fetch=srv)
    srv.down.add(RERANK.base_url())
    mon.check_all()
    c = capabilities(mon)
    assert not c.clinician_search and c.llm_features
    assert SEARCH_UNAVAILABLE in c.notices


def test_never_checked_counts_as_down():
    c = capabilities(EndpointMonitor(fetch=FakeServers()))
    assert not c.llm_features and not c.clinician_search and c.web_booking


def test_transport_errors_open_breaker_then_fast_fail():
    srv = FakeServers()
    mon = EndpointMonitor(fetch=srv)
    mon.check("chat")
    rec = InMemoryRecorder()
    br = CircuitBreaker(failure_threshold=2)
    cl = SharedModelClient(
        CHAT,
        mon,
        rec,
        retries=0,
        breaker=br,
        transport=ScriptedTransport([TransportError("http 503", retryable=True)]),
    )
    for _ in range(2):
        with pytest.raises(ModelUnavailable):
            cl.chat([{"role": "user", "content": "x"}], prompt_version="p1", max_tokens=4)
    with pytest.raises(ModelUnavailable):
        cl.chat([{"role": "user", "content": "x"}], prompt_version="p1", max_tokens=4)
    assert [r.outcome for r in rec.rows] == ["error", "error", "breaker_open"]


def test_standalone_identity_only_under_standalone_profile(monkeypatch):
    """Our own instance (Hub root, vLLM 0.27.1) is accepted only with CLINIC_MODEL_PROFILE=
    standalone; under the shared profile it is drift, and the DGX-4 identity is drift under
    standalone. An unknown profile accepts nothing."""
    srv = FakeServers()
    srv.ident[EMBED.base_url()][1:] = ["Qwen/Qwen3-Embedding-0.6B", "0.27.1"]
    assert EndpointMonitor(fetch=srv).check("embed").state == UNAVAILABLE
    monkeypatch.setenv("CLINIC_MODEL_PROFILE", "standalone")
    assert EndpointMonitor(fetch=srv).check("embed").state == AVAILABLE
    assert EndpointMonitor(fetch=FakeServers()).check("embed").state == UNAVAILABLE
    monkeypatch.setenv("CLINIC_MODEL_PROFILE", "other")
    assert EndpointMonitor(fetch=srv).check("embed").state == UNAVAILABLE


def test_standalone_compose_matches_shared_identity():
    from tests.serving.compose_facts import arg, compose

    svc = compose()["services"]
    for name, e in (("chat", CHAT), ("embed", EMBED), ("rerank", RERANK)):
        s = svc[name]
        assert s["profiles"] == ["standalone"] and s["restart"] == "no"
        assert s["command"][0] == e.repo_id
        assert arg(s["command"], "--revision") == e.revision
        assert arg(s["command"], "--served-model-name") == e.served_id
        assert arg(s["command"], "--gpu-memory-utilization")  # explicit cap (rule 11)
        assert s["image"] == "clinic-vllm:0.27.1"
        assert s["environment"]["CLINIC_REQUIRE_DEDICATED"] == "1"  # ADR 0017
