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
        assert r.server_version == "0.23.1rc1.dev1067+g487dfb341"  # DGX-4 pin (ADR 0020)
        assert r.model_id.endswith(CHAT.revision)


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


def test_h18_c7_network_path_between_sparks_fails_closed(monkeypatch) -> None:
    """H18-C7 (ADR 0020): the models are on DGX-4, reached over the LAN through clinic-egress.
    A broken path shows up here as the proxy answering 502 (upstream unreachable) or as a
    black hole (connection accepted, no answer). Through the REAL fetch path, both mark every
    endpoint UNAVAILABLE within the check timeout, the client then sends nothing, the front
    desk and red-flag rules stay on, and the endpoint comes back only when a check passes."""
    import http.server
    import json
    import socket
    import threading
    import time

    from services.models.client import InMemoryRecorder, ModelUnavailable
    from services.models.shared import (
        AVAILABLE,
        CHAT,
        SHARED,
        UNAVAILABLE,
        EndpointMonitor,
        SharedModelClient,
        capabilities,
    )
    from tests.serving.fakes import ScriptedTransport, reply

    mode = {"v": "ok"}
    ident = {e.name: e for e in SHARED.values()}

    class Proxy(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):  # no request text anywhere (H11-C6)
            pass

        def do_GET(self):  # noqa: N802
            if mode["v"] == "502":
                self.send_response(502)
                self.end_headers()
                return
            e = ident[self.server.endpoint_name]
            body = (
                {"version": e.vllm_version}
                if self.path == "/version"
                else {"data": [{"id": e.served_id, "root": e.roots[0]}]}
            )
            raw = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    servers = []
    for e in SHARED.values():
        srv = http.server.HTTPServer(("127.0.0.1", 0), Proxy)
        srv.endpoint_name = e.name
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        monkeypatch.setenv(e.url_env, f"http://127.0.0.1:{srv.server_port}")
    hole = socket.socket()  # accepts (backlog) but never answers
    hole.bind(("127.0.0.1", 0))
    hole.listen(8)
    try:
        mon = EndpointMonitor(timeout_s=0.5)
        assert all(s.state == AVAILABLE for s in mon.check_all().values())

        mode["v"] = "502"  # proxy up, DGX-4 unreachable
        assert {s.reason for s in mon.check_all().values()} == {"unreachable"}
        c = capabilities(mon)
        assert not c.llm_features and not c.redflag_classifier and not c.clinician_search
        assert c.redflag_rules and c.web_booking and c.dtmf_menu and c.human_transfer
        assert c.callback_queue and c.patient_non_template_output is False
        t = ScriptedTransport([reply("x", model="qwen-chat")])
        rec = InMemoryRecorder()
        with pytest.raises(ModelUnavailable):
            SharedModelClient(CHAT, mon, rec, transport=t, retries=0).chat(
                [{"role": "user", "content": "x"}], prompt_version="p", max_tokens=2
            )
        assert t.calls == [] and rec.rows[-1].outcome == "endpoint_unavailable"

        monkeypatch.setenv(CHAT.url_env, f"http://127.0.0.1:{hole.getsockname()[1]}")
        t0 = time.perf_counter()
        st = mon.check("chat")  # black hole: bounded by the check timeout
        assert st.state == UNAVAILABLE and st.reason == "unreachable"
        assert time.perf_counter() - t0 < 2.0

        mode["v"] = "ok"  # path back: available again only after a passing check
        monkeypatch.setenv(CHAT.url_env, f"http://127.0.0.1:{servers[0].server_port}")
        assert not mon.available("chat")
        assert mon.check("chat").state == AVAILABLE
    finally:
        hole.close()
        for srv in servers:
            srv.shutdown()
