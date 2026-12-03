"""Safety tests for H18: dependency on another team's shared model services (ADR 0016).

See docs/safety/hazard-log.md. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


def test_h18_c1_identity_drift_blocks_use() -> None:
    """H18-C1: served id, root and vLLM version are checked; any drift marks UNAVAILABLE and no
    request is sent."""
    from services.models.client import InMemoryRecorder, ModelUnavailable
    from services.models.shared import CHAT, EndpointMonitor, SharedModelClient
    from tests.serving.fakes import ScriptedTransport, reply

    for drifted in ({"id": "qwen-chat-v2"}, {"root": "Qwen/Other"}, {"version": "0.28.0"}, None):

        def fetch(url, _t, d=drifted):
            if d is None:
                raise OSError("down")
            if url.endswith("/version"):
                return {"version": d.get("version", CHAT.vllm_version)}
            return {
                "data": [{"id": d.get("id", CHAT.served_id), "root": d.get("root", CHAT.roots[0])}]
            }

        mon = EndpointMonitor([CHAT], fetch=fetch)
        mon.check("chat")
        t = ScriptedTransport([reply("x", model="qwen-chat")])
        with pytest.raises(ModelUnavailable):
            SharedModelClient(CHAT, mon, InMemoryRecorder(), transport=t).chat(
                [{"role": "user", "content": "x"}], prompt_version="p", max_tokens=2
            )
        assert t.calls == []


def test_h18_c2_every_call_records_endpoint_identity() -> None:
    """H18-C2: every call (success or failure) records endpoint, served model id, vLLM version."""
    from services.models.client import InMemoryRecorder, ModelUnavailable
    from services.models.shared import CHAT, EndpointMonitor, SharedModelClient
    from tests.serving.fakes import ScriptedTransport, reply

    def fetch(url, _t):
        if url.endswith("/version"):
            return {"version": CHAT.vllm_version}
        return {"data": [{"id": CHAT.served_id, "root": CHAT.roots[0]}]}

    mon = EndpointMonitor([CHAT], fetch=fetch)
    mon.check("chat")
    rec = InMemoryRecorder()
    t = ScriptedTransport([reply("ok", model="qwen-chat"), reply("x", model="wrong")])
    cl = SharedModelClient(CHAT, mon, rec, transport=t, retries=0)
    cl.chat([{"role": "user", "content": "x"}], prompt_version="p", max_tokens=2)
    with pytest.raises(ModelUnavailable):
        cl.chat([{"role": "user", "content": "x"}], prompt_version="p", max_tokens=2)
    assert len(rec.rows) == 2
    for r in rec.rows:
        assert r.endpoint == CHAT.base_url() and r.served_name == "qwen-chat"
        assert r.server_version == "0.27.1" and r.model_id.endswith(CHAT.revision)


def test_h18_c3_chat_outage_keeps_front_desk_and_rules() -> None:
    """H18-C3: chat endpoint down -> LLM features off with a notice; red-flag rules and the
    non-AI front-desk paths stay on; patient non-template output stays blocked."""
    from services.models.shared import EndpointMonitor, capabilities

    def fetch(url, _t):
        raise OSError("down")

    mon = EndpointMonitor(fetch=fetch)
    mon.check_all()
    c = capabilities(mon)
    assert not c.llm_features and not c.redflag_classifier and not c.clinician_search
    assert c.redflag_rules and c.web_booking and c.dtmf_menu and c.human_transfer
    assert c.callback_queue and c.notices
    assert c.patient_non_template_output is False


@pytest.mark.skip(reason="implemented in Phase 16 (production profile refuses shared endpoints)")
def test_h18_c4_production_refuses_shared_endpoints() -> None:
    """H18-C4: shared endpoints are for synthetic data only; a production deploy must use
    clinic-controlled instances (CLINIC_DEPLOY_PROFILE=production refuses shared URLs)."""


@pytest.mark.skip(reason="implemented in Phase 16 (load test under concurrent use)")
def test_h18_c5_load_competition_bounded() -> None:
    """H18-C5: client-side concurrency limit per endpoint; latency measured under load."""
