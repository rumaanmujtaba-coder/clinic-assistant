"""Bug H-1 / C-4 (2026-12-21): the periodic DGX-4 identity check and recovery after an outage.

Root causes found: (1) no monitor ran from startup (each consumer built its own lazily, on first
use); (2) the monitor loop had no guard and no logging; (3) an exception type the client did not
expect (e.g. `http.client.IncompleteRead`, upstream cut mid-reply) skipped both
`breaker.success()` and `breaker.failure()`: a half-open breaker kept its trial "in flight" for
ever, every later call failed `breaker_open` and the chat handed every message to staff until a
restart; (4) the health page showed the last result however old it was.

Offline only: fake fetch / transport, no network, no model, no Docker.
"""

from __future__ import annotations

import datetime as dt
import http.client
import threading
from pathlib import Path

import pytest
import yaml

from services.admin import health
from services.models import shared
from services.models.breaker import CLOSED, CircuitBreaker
from services.models.client import InMemoryRecorder, ModelClient, ModelUnavailable, TransportError
from services.models.shared import CHAT, EMBED, RERANK, EndpointMonitor

REPO = Path(__file__).resolve().parents[2]


class FakeDGX4:
    """/v1/models + /version for the three shared endpoints; `up` toggles an outage."""

    def __init__(self) -> None:
        self.up = True
        self.calls = 0

    def __call__(self, url: str, timeout: float) -> dict:
        self.calls += 1
        if not self.up:
            raise OSError("connection refused")
        if url.endswith("/version"):
            return {"version": shared.DGX4_VLLM}
        for e in (CHAT, EMBED, RERANK):
            if url.startswith(e.base_url()):
                return {"data": [{"id": e.served_id, "root": e.roots[0]}]}
        raise OSError("unknown url")


def _wait(cond, timeout: float = 3.0) -> bool:
    ev = threading.Event()
    for _ in range(int(timeout / 0.01)):
        if cond():
            return True
        ev.wait(0.01)
    return cond()


@pytest.fixture(autouse=True)
def _shared_profile(monkeypatch):
    monkeypatch.setenv("CLINIC_MODEL_PROFILE", "shared")
    for e in (CHAT, EMBED, RERANK):
        monkeypatch.delenv(e.url_env, raising=False)


# ---------------------------------------------------------------- the loop survives exceptions


def test_monitor_loop_keeps_running_after_an_exception(caplog):
    fake = FakeDGX4()
    mon = EndpointMonitor((CHAT,), fetch=fake, interval_s=0.02)
    rounds = {"n": 0}
    real = mon.check_all

    def flaky():
        rounds["n"] += 1
        if rounds["n"] <= 2:
            raise RuntimeError("boom outside check()")
        return real()

    mon.check_all = flaky  # type: ignore[method-assign]
    try:
        with caplog.at_level("WARNING", logger="clinic"):
            mon.start(wait=False)
            assert _wait(lambda: mon.available("chat")), "loop died after the exception"
        assert mon.running()
        assert mon.loop_errors == 2
        assert any("model.monitor.error" in r.getMessage() for r in caplog.records)
        assert all("boom" not in r.getMessage() for r in caplog.records)  # type only, no text
    finally:
        mon.stop()


def test_check_never_raises_even_if_the_url_lookup_fails(monkeypatch):
    mon = EndpointMonitor((CHAT,), fetch=FakeDGX4())

    def bad_url(self):
        raise RuntimeError("bad env")

    monkeypatch.setattr(shared.SharedEndpoint, "base_url", bad_url)
    st = mon.check("chat")
    assert st.state == shared.UNAVAILABLE and st.reason == "unreachable"


def test_start_is_idempotent_and_non_blocking_start_checks_first():
    fake = FakeDGX4()
    mon = EndpointMonitor((CHAT,), fetch=fake, interval_s=60)
    try:
        mon.start(wait=False)
        assert _wait(lambda: mon.available("chat"))  # first check ran at once, not after 60 s
        t = mon._thread
        mon.start()
        assert mon._thread is t  # no second loop thread
    finally:
        mon.stop()


def test_state_changes_are_logged(caplog):
    fake = FakeDGX4()
    mon = EndpointMonitor((CHAT,), fetch=fake)
    with caplog.at_level("WARNING", logger="clinic"):
        mon.check("chat")
        mon.check("chat")  # unchanged: not logged again
        fake.up = False
        mon.check("chat")
    msgs = [r.getMessage() for r in caplog.records if "model.endpoint.state" in r.getMessage()]
    assert len(msgs) == 2 and '"available"' in msgs[0] and '"unreachable"' in msgs[1]


# ---------------------------------------------------------------- recovery after an outage


def test_monitor_recovers_after_outage_without_restart():
    fake = FakeDGX4()
    mon = EndpointMonitor((CHAT, EMBED, RERANK), fetch=fake, interval_s=0.02)
    try:
        mon.start()
        assert all(mon.available(n) for n in ("chat", "embed", "rerank"))
        fake.up = False
        assert _wait(lambda: not mon.available("chat"))
        assert shared.capabilities(mon).redflag_classifier is False  # fail safe while down
        fake.up = True
        assert _wait(lambda: all(mon.available(n) for n in ("chat", "embed", "rerank")))
        assert shared.capabilities(mon).llm_features is True
    finally:
        mon.stop()


class _Transport:
    def __init__(self) -> None:
        self.mode = "down"

    def post_json(self, url: str, body: dict, timeout_s: float) -> dict:
        if self.mode == "down":
            raise TransportError("URLError", retryable=False)
        if self.mode == "cut":
            raise http.client.IncompleteRead(b"")
        if self.mode == "weird":
            return ["not", "a", "dict"]  # type: ignore[return-value]
        return {"model": "qwen-chat", "choices": [{"message": {"content": "ok"}}]}


def _client(transport, clock):
    rec = InMemoryRecorder()
    br = CircuitBreaker(clock=lambda: clock[0])
    c = ModelClient(
        CHAT.as_served_model(), rec, transport=transport, breaker=br, base_url="http://x",
        clock=lambda: clock[0], sleep=lambda s: None,
    )  # fmt: skip
    return c, br, rec


def _call(c):
    return c.chat([{"role": "user", "content": "synthetic"}], prompt_version="t", max_tokens=1)


@pytest.mark.parametrize("trial_fault", ["cut", "weird"])
def test_breaker_closes_again_after_an_unexpected_fault_in_the_half_open_trial(trial_fault):
    """Before the fix: the trial raised past the breaker and it stayed half-open for ever."""
    clock = [0.0]
    t = _Transport()
    c, br, rec = _client(t, clock)
    for _ in range(3):
        with pytest.raises(ModelUnavailable):
            _call(c)
    assert br.state == "open"
    clock[0] = 20.0  # past the 15 s cool-down: half-open, one trial
    t.mode = trial_fault
    with pytest.raises(ModelUnavailable):  # a model fault, not a crash
        _call(c)
    assert rec.rows[-1].outcome == "error"  # and it left a record (rule 4)
    assert br.state == "open"  # the trial failure re-opened it (no stuck trial)
    t.mode = "up"
    clock[0] = 40.0
    assert _call(c).text == "ok"  # models answer again -> next trial closes the breaker
    assert br.state == CLOSED
    assert _call(c).text == "ok"


def test_urllib_transport_maps_http_exceptions_to_retryable_transport_errors(monkeypatch):
    from services.models import client as client_mod

    def cut(*a, **k):
        raise http.client.IncompleteRead(b"")

    monkeypatch.setattr(client_mod.urllib.request, "urlopen", cut)
    with pytest.raises(TransportError) as exc:
        client_mod.UrllibTransport().post_json("http://x", {}, 1.0)
    assert exc.value.retryable


# ---------------------------------------------------------------- startup wiring


def test_one_process_monitor_shared_by_every_consumer(monkeypatch):
    monkeypatch.setattr(shared, "_PROCESS_MONITOR", None)
    a = shared.process_monitor()
    assert a is shared.process_monitor()
    assert set(a.endpoints) == {"chat", "embed", "rerank"}


def test_autostart_only_when_the_deployment_sets_the_flag(monkeypatch):
    started: list[bool] = []
    monkeypatch.setattr(shared, "_PROCESS_MONITOR", None)
    monkeypatch.setattr(EndpointMonitor, "start", lambda self, wait=True: started.append(wait))
    monkeypatch.delenv(shared.AUTOSTART_ENV, raising=False)
    assert shared.autostart_process_monitor() is None and started == []
    monkeypatch.setenv(shared.AUTOSTART_ENV, "1")
    assert shared.autostart_process_monitor() is shared.process_monitor()
    assert started == [False]  # non-blocking start: startup never waits on DGX-4


def test_backend_lifespan_starts_the_monitor(monkeypatch):
    from services.api import main

    calls: list[int] = []
    monkeypatch.setattr(main, "autostart_process_monitor", lambda: calls.append(1))
    src = (REPO / "services/api/main.py").read_text()
    assert "app.state.endpoint_monitor = autostart_process_monitor()" in src
    assert "autostart_process_monitor()" in (REPO / "services/voice/app.py").read_text()


def test_compose_enables_autostart_for_backend_and_voice():
    compose = yaml.safe_load((REPO / "deploy/compose.yaml").read_text())
    for svc in ("backend", "voice"):
        env = compose["services"][svc]["environment"]
        assert env.get(shared.AUTOSTART_ENV) == "1", svc


# ---------------------------------------------------------------- stale display


def _status(age_s: float, now: dt.datetime, reason: str = "ok"):
    return shared.EndpointStatus(
        "chat", shared.AVAILABLE if reason == "ok" else shared.UNAVAILABLE, reason,
        "http://172.20.0.1:8103", "qwen-chat", CHAT.roots[0], shared.DGX4_VLLM,
        now - dt.timedelta(seconds=age_s),
    )  # fmt: skip


class _Mon:
    endpoints = ("chat",)

    def __init__(self, st) -> None:
        self.st = st

    def status(self, name):
        return self.st


@pytest.mark.parametrize(
    ("age_s", "state", "pin_ok", "stale"),
    [(30, "available", True, False), (599, "available", True, False), (601, "stale", False, True),
     (13 * 86400, "stale", False, True)],
)  # fmt: skip
def test_health_shows_stale_never_a_stale_up(age_s, state, pin_ok, stale):
    now = dt.datetime(2026, 12, 21, 7, 0, tzinfo=dt.UTC)
    out = health.EndpointPins(lambda: [_Mon(_status(age_s, now))], now=lambda: now).check()
    chat = next(e for e in out if e["name"] == "chat")
    assert (chat["state"], chat["pin_ok"], chat["stale"]) == (state, pin_ok, stale)
    assert chat["age_s"] == age_s
    egress = health.egress_from_endpoints(out)
    assert egress["status"] == ("stale" if stale else "up")


def test_health_page_maps_stale_to_the_stale_badge():
    src = (REPO / "apps/web/src/pages/admin/HealthPage.tsx").read_text()
    assert 'e.stale || e.state === "stale" ? "stale"' in src
    badge = (REPO / "apps/web/src/components/HealthBadge.tsx").read_text()
    assert 'stale: { icon: "◔", label: "health.stale"' in badge  # icon + text
    assert 'stale: "stale"' in badge  # egress row too
