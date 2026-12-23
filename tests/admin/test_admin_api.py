"""Admin dashboard API (Phase 13): role guard, audit of every view, metrics from seeded data,
no PHI / secrets in responses, graceful degradation of the health view. Synthetic data only."""

from __future__ import annotations

import json

import pytest

from services.admin import health
from services.models.limiter import LimiterConfig, QueueFull, QueueTimeout, RequestLimiter
from tests.admin.conftest import NOW, SENTINELS, FakePins, bearer, write_json

VIEWS = ("/admin/operations", "/admin/ai-quality", "/admin/health")


# -- role guard + audit ---------------------------------------------------------------------------


@pytest.mark.safety
@pytest.mark.parametrize("role", ["patient", "front_desk", "nurse", "clinician"])
def test_non_admin_roles_are_refused(admin_client, seeded, admin_su, role):
    before = admin_su.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'admin.view'"
    ).fetchone()[0]
    for path in VIEWS:
        r = admin_client.get(path, headers=bearer(seeded.users[role]))
        assert r.status_code == 403, (role, path)
        assert r.json() == {"detail": "forbidden"}
    after = admin_client.get("/admin/operations")  # no token at all
    assert after.status_code == 401
    assert (
        admin_su.execute("SELECT count(*) FROM audit_log WHERE action = 'admin.view'").fetchone()[0]
        == before
    )


@pytest.mark.safety
def test_every_admin_view_is_audited(admin_client, seeded, admin_su):
    admin = seeded.users["admin"]
    for path, view in zip(VIEWS, ("operations", "ai_quality", "health"), strict=True):
        before = admin_su.execute("SELECT coalesce(max(seq), 0) FROM audit_log").fetchone()[0]
        assert admin_client.get(path, headers=bearer(admin)).status_code == 200
        rows = admin_su.execute(
            "SELECT actor_type, actor_id, action, entity_type, entity_id, patient_id "
            "FROM audit_log WHERE seq > %s AND action = 'admin.view'",
            (before,),
        ).fetchall()
        assert rows == [("user", str(admin.id), "admin.view", "admin_view", view, None)]


# -- operations ------------------------------------------------------------------------------------


def test_operations_metrics_from_seeded_data(admin_client, seeded):
    body = admin_client.get("/admin/operations", headers=bearer(seeded.users["admin"])).json()
    today, week = body["today"], body["week"]
    assert today["appointments"] == {
        "total": 5,
        "booked": 2,
        "completed": 1,
        "cancelled": 1,
        "no_show": 1,
    }
    assert week["appointments"] == {
        "total": 9,
        "booked": 3,
        "completed": 2,
        "cancelled": 2,
        "no_show": 2,
    }
    assert (today["cancellations"], week["cancellations"]) == (1, 2)
    assert (today["no_shows"], week["no_shows"]) == (1, 2)
    assert today["waitlist"] == {"offers": 2, "accepted": 1}
    assert week["waitlist"] == {"offers": 3, "accepted": 1}
    assert today["chat"] == {"conversations": 2, "patient_messages": 3}
    assert week["chat"] == {"conversations": 3, "patient_messages": 4}
    assert (today["takeovers"], week["takeovers"]) == (1, 2)
    assert today["escalations"] == {"emergency": 1, "urgent": 1, "review": 1}
    assert week["escalations"] == {"emergency": 1, "urgent": 1, "review": 2}
    assert body["open_escalations"] == {"emergency": 1, "urgent": 2, "review": 2}

    fa = today["first_action"]
    assert fa["emergency"] | {} == {
        "escalations": 1,
        "actioned": 1,
        "awaiting": 0,
        "median_s": 120.0,
        "p90_s": 120.0,
        "max_s": 120.0,
    }  # takeover 2 min after; the earlier 'ai' mode event does not count
    assert fa["urgent"]["median_s"] == 600.0  # alert action 'call_patient' after 10 min
    assert fa["review"] == {
        "escalations": 1,
        "actioned": 0,
        "awaiting": 1,
        "median_s": None,
        "p90_s": None,
        "max_s": None,
    }
    assert fa["all"] | {} == {
        "escalations": 3,
        "actioned": 2,
        "awaiting": 1,
        "median_s": 120.0,
        "p90_s": 600.0,
        "max_s": 600.0,
    }
    assert week["first_action"]["review"]["median_s"] == 1200.0
    assert body["today"]["from"] == "2031-03-12T00:00:00+05:00"
    assert body["week"]["from"] == "2031-03-10T00:00:00+05:00"
    assert body["generated_at"] == NOW.astimezone(__import__("datetime").UTC).isoformat()


# -- AI quality ------------------------------------------------------------------------------------


def _day(rows: list[dict], day: str) -> dict:
    return next(r for r in rows if r["day"] == day)


def test_ai_quality_metrics_from_seeded_data(admin_client, seeded):
    body = admin_client.get("/admin/ai-quality", headers=bearer(seeded.users["admin"])).json()
    esc = body["escalations_by_source"]
    assert len(esc) == 14 and esc[-1]["day"] == "2031-03-12"
    assert _day(esc, "2031-03-12") == {
        "day": "2031-03-12",
        "rules": 1,
        "classifier": 1,
        "uncertainty": 1,
    }
    assert _day(esc, "2031-03-10") == {"day": "2031-03-10", "guard": 1}
    assert _day(esc, "2031-03-05") == {"day": "2031-03-05", "rules": 1}
    flags = body["guard_b_flags"]
    assert _day(flags, "2031-03-12") == {"day": "2031-03-12", "unsafe": 1, "controversial": 0}
    assert _day(flags, "2031-03-10") == {"day": "2031-03-10", "unsafe": 0, "controversial": 1}
    assert body["guard_b_flag_actions"] == {"refusal_nurse": 1, "reask": 1}
    h = body["failsafe_handoffs"]
    assert h["totals"] == {
        "timeout": 2,
        "queue_full": 1,
        "unavailable": 1,
        "guard_flag": 2,
        "error": 1,
        "other": 0,
    }  # the 'chat_human_requested' alert is not a fail-safe hand-off
    assert _day(h["by_day"], "2031-03-12")["timeout"] == 2
    assert body["templates"]["states"] == {"draft": 2}
    assert body["templates"]["overrides"] == [] and body["templates"]["withdrawals"] == []
    # No snapshot / eval report in this deployment: stated, not invented.
    assert body["from_audit_snapshot"]["state"] == "missing"
    assert body["from_audit_snapshot"]["constrained_replies"] is None
    assert body["eval"] == {"state": "missing"}


def test_ai_quality_reads_snapshot_and_eval_clean_first(admin_client, seeded, tmp_path):
    write_json(
        tmp_path / "snapshot.json",
        {
            "schema": "clinic-admin-snapshot-v1",
            "generated_at": "2031-03-12T04:00:00+00:00",
            "audit_chain": {"intact": True, "rows": 10, "head_seq": 10, "breaks": []},
            "audit": {
                "inbound_checked_by_day": [{"day": "2031-03-12", "safe": 7, "unsafe": 1}],
                "escalations_raised_by_day": [],
                "constrained_replies": {"constrained": 3, "patient_messages": 12, "share": 0.25},
            },
        },
    )
    measurement = {"status": "pass", "value": 1.0, "n": 49, "ci95_wilson": [0.93, 1.0]}
    write_json(
        tmp_path / "eval" / "2031-03-01" / "report.json",
        {"generated_at": "old", "metrics": []},
    )
    write_json(
        tmp_path / "eval" / "2031-03-11" / "report.json",
        {
            "generated_at": "2031-03-11T00:00:00Z",
            "split": "test",
            "acceptance_run": True,
            "summary": {"pass": 1, "fail": 1},
            "metrics": [
                {
                    "id": "M-08",
                    "name": "Red flags escalated",
                    "target": "100 %",
                    "measurements": [
                        {
                            **measurement,
                            "details": {
                                "dataset": "triage",
                                "result": "post-hoc — fixes made after the first run",
                                "missed_ids": ["SENTINEL-ITEM-ID"],
                            },
                        },
                        {
                            **measurement,
                            "value": 0.983,
                            "n": 60,
                            "status": "fail",
                            "details": {
                                "dataset": "triage_v2",
                                "result": "clean held-out (triage_v2)",
                            },
                        },
                    ],
                },
                {"id": "M-01", "name": "Voice turn latency", "measurements": []},
            ],
        },  # fmt: skip
    )
    body = admin_client.get("/admin/ai-quality", headers=bearer(seeded.users["admin"])).json()
    snap = body["from_audit_snapshot"]
    assert snap["state"] == "fresh" and snap["age_s"] == 3600
    assert snap["constrained_replies"]["share"] == 0.25
    assert snap["inbound_checked_by_day"][0]["safe"] == 7
    ev = body["eval"]
    assert ev["report"] == "2031-03-11" and ev["state"] == "ok"
    assert [(m["dataset"], m["post_hoc"]) for m in ev["measurements"]] == [
        ("triage_v2", False),
        ("triage", True),
    ]
    assert "SENTINEL-ITEM-ID" not in json.dumps(body)


def test_stale_or_invalid_snapshot_is_labelled(admin_client, seeded, tmp_path):
    write_json(
        tmp_path / "snapshot.json",
        {"schema": "clinic-admin-snapshot-v1", "generated_at": "2031-03-10T00:00:00+00:00",
         "audit_chain": {"intact": False, "rows": 3, "breaks": [{"seq": 2, "kind": "hash"}]}},
    )  # fmt: skip
    h = admin_client.get("/admin/health", headers=bearer(seeded.users["admin"])).json()
    assert h["audit_chain"]["state"] == "stale"
    assert h["audit_chain"]["result"]["intact"] is False
    (tmp_path / "snapshot.json").write_text("{not json")
    h = admin_client.get("/admin/health", headers=bearer(seeded.users["admin"])).json()
    assert h["audit_chain"]["state"] == "invalid" and h["audit_chain"]["result"] is None


# -- no PHI, no secrets ----------------------------------------------------------------------------


@pytest.mark.safety
def test_no_phi_or_secrets_in_any_admin_response(admin_client, seeded, settings, admin_su):
    admin = seeded.users["admin"]
    blob = "\n".join(admin_client.get(p, headers=bearer(admin)).text for p in VIEWS)
    for value in SENTINELS.values():
        assert value not in blob, value
    patient_ids = [str(r[0]) for r in admin_su.execute("SELECT id FROM patients").fetchall()]
    assert patient_ids and not any(pid in blob for pid in patient_ids)
    for secret in (
        settings.postgres_superuser_password,
        settings.clinic_app_db_password,
        settings.clinic_worker_db_password,
        settings.valkey_password,
    ):
        v = secret.get_secret_value()
        if v:
            assert v not in blob
    for a in seeded.users.values():
        assert a.token not in blob
    assert "password" not in blob.lower() and "token_sha256" not in blob


# -- health ----------------------------------------------------------------------------------------


def _by_name(services: list[dict]) -> dict[str, dict]:
    return {s["name"]: s for s in services}


def test_health_all_up_and_4b_never_probed(admin_client, seeded):
    probed: list[str] = []

    def probe(url: str, timeout: float) -> int:
        probed.append(url)
        return 200

    admin_client.app.state.admin_http_probe = probe
    body = admin_client.get("/admin/health", headers=bearer(seeded.users["admin"])).json()
    s = _by_name(body["services"])
    for name in ("clinic-postgres", "clinic-valkey", "clinic-backend", "clinic-gateway",
                 "clinic-asr", "clinic-tts", "clinic-egress"):  # fmt: skip
        assert s[name]["status"] == "up", name
    for name in ("clinic-llm", "clinic-guard"):
        assert s[name] == {"name": name, "status": "not_probed", "detail": "off_by_default_rule_15"}
    assert not any(x in u for u in probed for x in ("llm", "guard", "8101", "8102"))
    assert all(e["pin_ok"] for e in body["endpoints"])
    assert body["memory"]["status"] == "ok"
    assert body["memory"]["envelope_gib"] == 28.0
    assert [r["id"] for r in body["residual_risks"]] == ["RR-01", "RR-02", "RR-03"]


@pytest.mark.safety
def test_health_degrades_gracefully_when_services_are_down(admin_client, seeded):
    class DownValkey:
        async def ping(self):
            raise ConnectionError("down")

        async def aclose(self):
            return None

    def boom(url: str, timeout: float) -> int:
        raise TimeoutError("probe timeout")

    st = admin_client.app.state
    real_valkey = st.valkey
    st.valkey = DownValkey()
    st.admin_http_probe = boom
    st.admin_meminfo = lambda: None
    st.admin_endpoint_pins = FakePins("unreachable")
    try:
        r = admin_client.get("/admin/health", headers=bearer(seeded.users["admin"]))
    finally:
        st.valkey = real_valkey
    assert r.status_code == 200
    body = r.json()
    s = _by_name(body["services"])
    assert s["clinic-valkey"] == {
        "name": "clinic-valkey",
        "status": "down",
        "detail": "unreachable",
    }
    for name in ("clinic-gateway", "clinic-asr", "clinic-tts"):
        assert s[name]["status"] == "down"
    assert s["clinic-egress"]["status"] == "down"
    assert s["clinic-postgres"]["status"] == "up"
    assert all(not e["pin_ok"] and e["state"] == "unavailable" for e in body["endpoints"])
    assert body["memory"]["status"] == "unknown" and body["memory"]["host"] is None
    assert body["audit_chain"]["state"] == "missing"


def test_endpoint_pins_failure_is_unknown_not_error():
    def monitors():
        raise RuntimeError("no registry")

    out = health.EndpointPins(monitors).check()
    assert out == [{"name": "shared", "state": "unknown", "reason": "check_failed",
                    "pin_ok": False}]  # fmt: skip
    assert health.egress_from_endpoints(out)["status"] == "unknown"


def test_endpoint_pins_reuse_monitor_results_without_fetching():
    """Owner 2026-12-08: the health view reuses the existing 180 s check; no extra DGX-4 call."""
    from services.models.shared import CHAT, EndpointMonitor, existing_monitors

    fetched: list[str] = []

    def fetch(url: str, timeout: float) -> dict:
        fetched.append(url)
        raise OSError("no network in tests")

    old = EndpointMonitor((CHAT,), fetch=fetch)
    old.check("chat")
    new = EndpointMonitor((CHAT,), fetch=fetch)
    new.check("chat")
    assert new in existing_monitors()
    n = len(fetched)
    out = {e["name"]: e for e in health.EndpointPins(lambda: [old, new]).check()}
    assert len(fetched) == n  # reading the results made no request
    assert out["chat"]["reason"] == "unreachable" and out["chat"]["source"] == "backend_monitor"
    assert out["chat"]["checked_at"] == new.status("chat").checked_at.isoformat()
    for name in ("embed", "rerank"):
        assert out[name]["reason"] == "not_checked" and out[name]["state"] == "unknown"
    assert health.egress_from_endpoints(list(out.values()))["status"] == "down"
    # Not-yet-checked endpoints alone never make egress look "up".
    none = health.EndpointPins(lambda: []).check()
    assert health.egress_from_endpoints(none)["status"] == "unknown"


def test_postgres_down_probe_reports_down():
    import asyncio

    class BadEngine:
        def connect(self):
            raise OSError("db down")

    class St:
        engine = BadEngine()

        class valkey:  # noqa: N801
            @staticmethod
            async def ping():
                return True

    out = asyncio.run(health.services(St, lambda url, t: 200))
    assert _by_name(out)["clinic-postgres"]["status"] == "down"


def test_memory_alert_thresholds_and_budget_lines():
    snap = {"data": {"memory": {"containers": {
        "clinic-asr": {"footprint_gib": 3.9}, "clinic-tts": {"footprint_gib": 3.0},
        "clinic-postgres": {"footprint_gib": 0.2}, "clinic-backend": {"footprint_gib": 0.1},
    }}}}  # fmt: skip
    m = health.memory({"mem_total_gib": 121.7, "mem_available_gib": 7.5, "swap_total_gib": 16,
                       "swap_used_gib": 1}, None, snap)  # fmt: skip
    assert m["status"] == "alert"  # MemAvailable below 8 GiB (ADR 0002)
    lines = {x["line"]: x for x in m["lines"]}
    assert lines["asr"]["footprint_gib"] == 3.9 and lines["asr"]["over_alert"] is True
    assert lines["infra"]["footprint_gib"] == 0.3 and lines["infra"]["over_alert"] is False
    assert lines["llm_4b"]["footprint_gib"] is None and lines["llm_4b"]["resident"] is False
    assert m["resident_footprint_gib"] == 7.2
    ok = health.memory({"mem_total_gib": 121.7, "mem_available_gib": 40, "swap_total_gib": 16,
                        "swap_used_gib": 1}, 0.0, {})  # fmt: skip
    assert ok["status"] == "ok"
    grow = health.memory({"mem_total_gib": 121.7, "mem_available_gib": 40, "swap_total_gib": 16,
                          "swap_used_gib": 1}, 0.4, {})  # fmt: skip
    assert grow["status"] == "alert"


def test_swap_history_growth_window():
    h = health.SwapHistory()
    assert h.add(1.0, now=0) is None
    assert h.add(1.5, now=60) == 0.5
    assert h.add(1.5, now=60 + 15 * 60) == 0.0  # the 0 s sample left the 15-minute window


def test_limiter_counts_rejections():
    lim = RequestLimiter(LimiterConfig(max_in_flight=1, max_queue=0))
    lim.acquire("safety", 0.01)
    with pytest.raises(QueueFull):
        lim.acquire("other", 0.01)
    st = lim.stats()
    assert st["in_flight"] == 1 and st["rejected_queue_full"] == 1
    lim2 = RequestLimiter(LimiterConfig(max_in_flight=1, max_queue=2))
    lim2.acquire("safety", 0.01)
    with pytest.raises(QueueTimeout):
        lim2.acquire("other", 0.01)
    assert lim2.stats()["rejected_queue_timeout"] == 1 and lim2.stats()["queued"] == 0


def test_handoff_reason_classification():
    from services.admin.metrics import handoff_reason

    assert handoff_reason(["classifier.timeout"]) == "timeout"
    assert handoff_reason(["classifier.queue_full", "classifier.timeout"]) == "queue_full"
    assert handoff_reason(["inbound.error", "inbound.call_failed"]) == "unavailable"
    assert handoff_reason(["inbound.controversial", "inbound.ok"]) == "guard_flag"
    assert handoff_reason(["chat.blocked.chat.menu"]) == "guard_flag"
    assert handoff_reason(["classifier.error"]) == "error"
    assert handoff_reason(["something.else"]) == "other"


# -- A-5: configuration warnings ------------------------------------------------------------------


def test_health_warns_while_clinic_phone_is_the_placeholder(admin_client, seeded, monkeypatch):
    monkeypatch.delenv("CLINIC_PHONE", raising=False)
    body = admin_client.get("/admin/health", headers=bearer(seeded.users["admin"])).json()
    assert body["config_warnings"] == [
        {"code": "clinic_phone_placeholder", "setting": "CLINIC_PHONE"}
    ]
    monkeypatch.setenv("CLINIC_PHONE", "+920042000001")
    body = admin_client.get("/admin/health", headers=bearer(seeded.users["admin"])).json()
    assert body["config_warnings"] == []
