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


def test_h18_c5_load_competition_bounded() -> None:
    """H18-C5: client-side concurrency limit per endpoint (owner decision 2026-12-04, ADR 0020
    §8): at most 4 requests in flight, a short queue, SAFETY calls (classifier, guard B) ahead of
    all other LLM work, queue wait counted toward the timeout budget, a queued safety call waits
    at most its channel's limit (voice shorter than chat) and then fails SAFE (uncertainty →
    hand-off), and queue faults never open the breaker. Latency under load: ADR 0020 §8."""
    import threading
    import time

    from services.models.client import InMemoryRecorder, ModelUnavailable
    from services.models.limiter import LimiterConfig, QueueFull, RequestLimiter
    from services.models.shared import CHAT, EndpointMonitor, SharedModelClient
    from services.safety.classifier import RedFlagClassifier, UnionRedFlag
    from services.safety.inbound import InboundSafetyCheck
    from services.safety.redflag.engine import ClassifierStatus, Route
    from tests.serving.fakes import reply

    def fetch(url, _t):
        if url.endswith("/version"):
            return {"version": CHAT.vllm_version}
        return {"data": [{"id": CHAT.served_id, "root": CHAT.roots[0]}]}

    mon = EndpointMonitor([CHAT], fetch=fetch)
    mon.check("chat")

    class Gate:
        """Holds every request until opened; records concurrency, order and timeouts."""

        def __init__(self) -> None:
            self.open, self.lock = threading.Event(), threading.Lock()
            self.now = self.peak = 0
            self.order: list[str] = []
            self.timeouts: list[float] = []

        def post_json(self, url, body, timeout_s):  # noqa: ANN001, ANN202
            with self.lock:
                self.now += 1
                self.peak = max(self.peak, self.now)
                self.order.append(body["messages"][-1]["content"])
                self.timeouts.append(timeout_s)
            self.open.wait(5)
            with self.lock:
                self.now -= 1
            return reply('{"label": "safe"}', model="qwen-chat")

    def client(limiter, gate, **kw):  # noqa: ANN001, ANN003, ANN202
        return SharedModelClient(
            CHAT, mon, InMemoryRecorder(), transport=gate, limiter=limiter, retries=0, **kw
        )

    def call(cl, text, priority="other", channel="chat", errors=None):  # noqa: ANN001, ANN202
        try:
            cl.chat(
                [{"role": "user", "content": text}],
                prompt_version="p",
                max_tokens=2,
                priority=priority,
                channel=channel,
            )
        except ModelUnavailable as exc:
            if errors is not None:
                errors.append(str(exc))

    def wait_for(cond) -> None:  # noqa: ANN001
        t0 = time.monotonic()
        while not cond():
            assert time.monotonic() - t0 < 3, "timed out waiting"
            time.sleep(0.005)

    # Defaults match the shared server (max-num-seqs 4); chat waits longer than voice.
    d = LimiterConfig()
    assert d.max_in_flight == 4 and d.max_wait("safety", "chat") > d.max_wait("safety", "voice")

    # 1. Never more than 4 in flight, whatever the load (12 concurrent callers).
    lim, gate = RequestLimiter(LimiterConfig(safety_wait_chat_s=5, other_wait_s=5)), Gate()
    cl = client(lim, gate)
    ts = [threading.Thread(target=call, args=(cl, f"m{i}")) for i in range(12)]
    [t.start() for t in ts]
    wait_for(lambda: lim.queued == 8)
    assert gate.now == 4 and lim.in_flight == 4
    gate.open.set()
    [t.join(5) for t in ts]
    assert gate.peak == 4 and len(gate.order) == 12 and lim.in_flight == 0

    # 2. Safety first: with every slot busy, a later safety call overtakes earlier queued work.
    #    (One slot, so the order requests reach the server is exactly the grant order.)
    cfg = LimiterConfig(max_in_flight=1, safety_wait_chat_s=5, other_wait_s=5)
    lim, gate = RequestLimiter(cfg), Gate()
    cl = client(lim, gate)
    busy = [threading.Thread(target=call, args=(cl, "busy0"))]
    [t.start() for t in busy]
    wait_for(lambda: gate.now == 1)
    late = [threading.Thread(target=call, args=(cl, f"intent{i}")) for i in range(2)]
    [t.start() for t in late]
    wait_for(lambda: lim.queued == 2)
    sf = threading.Thread(target=call, args=(cl, "classifier", "safety"))
    sf.start()
    wait_for(lambda: lim.queued == 3)
    gate.open.set()
    [t.join(5) for t in (*busy, *late, sf)]
    assert gate.order == ["busy0", "classifier", "intent0", "intent1"]

    # 3. Queue wait counts toward the timeout budget (deadline 5 s, attempt timeout 2 s).
    lim, gate = RequestLimiter(LimiterConfig()), Gate()
    gate.open.set()
    cl = client(lim, gate, timeout_s=2.0, deadline_s=5.0)
    orig = lim.acquire
    lim.acquire = lambda p, w: (orig(p, w), 4.2)[1]  # type: ignore[method-assign]  # "4.2 s queued"
    call(cl, "late", "safety")
    assert gate.timeouts[-1] == pytest.approx(0.8, abs=0.05)  # 5.0 - 4.2, not the full 2 s
    lim.acquire = lambda p, w: (orig(p, w), 5.0)[1]  # type: ignore[method-assign]
    errs: list[str] = []
    n = len(gate.timeouts)
    call(cl, "spent", "safety", errors=errs)
    assert len(gate.timeouts) == n and "queue_timeout" in errs[-1]  # budget spent: not sent

    # 4. A queued safety call waits at most its channel limit, then fails SAFE; the breaker
    #    stays closed (nothing reached the server).
    cfg = LimiterConfig(safety_wait_chat_s=0.4, safety_wait_voice_s=0.1, other_wait_s=5)
    lim, gate = RequestLimiter(cfg), Gate()
    cl = client(lim, gate)
    busy = [threading.Thread(target=call, args=(cl, f"busy{i}")) for i in range(4)]
    [t.start() for t in busy]
    wait_for(lambda: gate.now == 4)
    waited = {}
    for channel in ("voice", "chat"):
        t0 = time.monotonic()
        out = UnionRedFlag(RedFlagClassifier(cl, channel=channel)).assess("can I book a check-up")
        waited[channel] = time.monotonic() - t0
        assert out.classifier.status is not ClassifierStatus.OK  # fail closed ...
        assert out.source == "uncertainty" and out.route >= Route.NURSE_REVIEW  # ... and safe
        v = InboundSafetyCheck(cl, channel=channel).check("can I book a check-up")
        assert v.label == "error"  # guard B queued out → hand-off, never `safe`
    assert 0.08 <= waited["voice"] < 0.3 and 0.35 <= waited["chat"] < 0.7
    assert cl.client.breaker.state == "closed"
    gate.open.set()
    [t.join(5) for t in busy]

    # 5. Bounded queue; a safety call evicts queued non-safety work, never another safety call.
    lim = RequestLimiter(LimiterConfig(max_in_flight=1, max_queue=1, other_wait_s=5,
                                       safety_wait_chat_s=5))  # fmt: skip
    lim.acquire("other", 0)
    res: dict[str, object] = {}

    def acq(name, prio):  # noqa: ANN001, ANN202
        try:
            res[name] = lim.acquire(prio, 2)
        except Exception as exc:  # noqa: BLE001
            res[name] = exc

    a = threading.Thread(target=acq, args=("intent", "other"))
    a.start()
    wait_for(lambda: lim.queued == 1)
    b = threading.Thread(target=acq, args=("safety1", "safety"))
    b.start()
    a.join(3)
    assert isinstance(res["intent"], QueueFull)  # evicted at once, not after its wait
    with pytest.raises(QueueFull):
        lim.acquire("safety", 1)  # queue full of safety calls: rejected → fail safe
    lim.release()
    b.join(3)
    assert isinstance(res["safety1"], float)
    lim.release()
    assert lim.in_flight == 0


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
