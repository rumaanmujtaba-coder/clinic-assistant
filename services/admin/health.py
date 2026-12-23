"""System health for the admin dashboard. Every probe is read-only, bounded and never raises.

- Our services: Postgres (SELECT 1 on the app session), Valkey (PING), the backend itself, and
  HTTP `/health` of the gateway and the speech services (0.5 s timeout). A failed probe shows the
  service as `down` / `unreachable`; the page still renders (graceful degradation).
- The 4B pair (clinic-llm, clinic-guard) and the standalone 30B/embed/rerank are OFF by default
  (ADR 0016, standalone profiles) and are NEVER probed from here (CLAUDE.md rule 15).
- DGX-4 shared endpoints: the LAST RESULT of the backend's existing identity/version-pin checks
  (`EndpointMonitor`, ADR 0016 §3 / ADR 0020 §3, every 180 s). This view makes no call to DGX-4.
  A result older than `STALE_AFTER_S` (10 min) is shown as `stale`, never `up` (H-1).
- The client-side limiter (ADR 0020 §8): queue depth, in flight, rejections since start.
- Memory: /proc/meminfo against the ADR 0002 envelope; per-service footprints come from the
  operator snapshot (the backend cannot see other containers).
- Configuration warnings (owner item A-5): the clinic phone patients are told to call is still
  the synthetic placeholder (set CLINIC_PHONE in deploy/.env and restart backend + voice).
"""

from __future__ import annotations

import asyncio
import collections
import datetime as dt
import os
import threading
import time
import urllib.request
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from services.admin import reference
from services.models.shared import STALE_AFTER_S

UP, DOWN, NOT_PROBED, UNKNOWN, STALE = "up", "down", "not_probed", "unknown", "stale"

# Our HTTP-probed services: name -> (env override, default URL inside clinic-internal).
HTTP_PROBES: dict[str, tuple[str, str]] = {
    "clinic-gateway": ("CLINIC_PROBE_GATEWAY_URL", "http://clinic-gateway:8099/healthz"),
    "clinic-asr": ("CLINIC_PROBE_ASR_URL", "http://clinic-asr:8000/health"),
    "clinic-tts": ("CLINIC_PROBE_TTS_URL", "http://clinic-tts:8000/health"),
}
# Off by default; never probed (rule 15 for the 4B pair; standalone profile for the rest).
NOT_PROBED_SERVICES: dict[str, str] = {
    "clinic-llm": "off_by_default_rule_15",
    "clinic-guard": "off_by_default_rule_15",
    "clinic-chat": "standalone_profile_off",
    "clinic-embed": "standalone_profile_off",
    "clinic-rerank": "standalone_profile_off",
}
PROBE_TIMEOUT_S = 0.5

HttpProbe = Callable[[str, float], int]


def _http_status(url: str, timeout_s: float) -> int:
    with urllib.request.urlopen(url, timeout=timeout_s) as r:  # noqa: S310 - fixed internal URLs
        return int(r.status)


def probe_http(name: str, probe: HttpProbe = _http_status) -> dict[str, Any]:
    env, default = HTTP_PROBES[name]
    url = os.environ.get(env, default)
    try:
        code = probe(url, PROBE_TIMEOUT_S)
        return {"name": name, "status": UP if 200 <= code < 300 else DOWN, "detail": f"http_{code}"}
    except Exception:  # noqa: BLE001 - a failed probe is a status, never an error
        return {"name": name, "status": DOWN, "detail": "unreachable"}


class EndpointPins:
    """The last result of the backend's existing version-pin checks (owner, 2026-12-08).

    The chat models and the staff-message guard each run an `EndpointMonitor` (startup check, then
    every 180 s). This view only READS their last status: it never fetches from DGX-4 itself. An
    endpoint no monitor watches yet (built lazily on first use) is shown as `not_checked`."""

    ENDPOINTS = ("chat", "embed", "rerank")

    def __init__(
        self,
        monitors: Callable[[], list[Any]] | None = None,
        now: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self._monitors = monitors
        self._now = now or now_utc

    def _list(self) -> list[Any]:
        if self._monitors is not None:
            return self._monitors()
        from services.models.shared import existing_monitors

        return existing_monitors()

    def check(self) -> list[dict[str, Any]]:
        try:
            latest: dict[str, Any] = {}
            for mon in self._list():
                for name in mon.endpoints:
                    st = mon.status(name)
                    cur = latest.get(name)
                    if st.checked_at is not None and (
                        cur is None or cur.checked_at is None or st.checked_at > cur.checked_at
                    ):
                        latest[name] = st
                    elif cur is None:
                        latest[name] = st
            result = []
            for name in self.ENDPOINTS:
                st = latest.get(name)
                if st is None:
                    result.append({"name": name, "state": UNKNOWN, "reason": "not_checked",
                                   "pin_ok": False, "endpoint": None, "observed_served_id": None,
                                   "observed_root": None, "observed_version": None,
                                   "checked_at": None, "source": "no_monitor"})  # fmt: skip
                    continue
                d = asdict(st)
                d["checked_at"] = st.checked_at.isoformat() if st.checked_at else None
                age = (self._now() - st.checked_at).total_seconds() if st.checked_at else None
                d["age_s"] = round(age) if age is not None else None
                # H-1: a result older than 10 min is `stale`, never a stale "up".
                d["stale"] = age is not None and age > STALE_AFTER_S
                d["pin_ok"] = st.reason == "ok" and not d["stale"]
                if d["stale"]:
                    d["state"] = STALE
                d["source"] = "backend_monitor"
                result.append(d)
            return result
        except Exception:  # noqa: BLE001
            return [{"name": "shared", "state": UNKNOWN, "reason": "check_failed",
                     "pin_ok": False}]  # fmt: skip


def limiter_stats() -> list[dict[str, Any]]:
    from services.models.limiter import existing_limiters

    return [{"endpoint": name, **lim.stats()} for name, lim in sorted(existing_limiters().items())]


def read_meminfo(path: Path = Path("/proc/meminfo")) -> dict[str, float] | None:
    try:
        vals = {}
        for line in path.read_text().splitlines():
            k, v = line.split(":", 1)
            vals[k] = int(v.split()[0]) / 1048576  # kB -> GiB
        return {
            "mem_total_gib": round(vals["MemTotal"], 2),
            "mem_available_gib": round(vals["MemAvailable"], 2),
            "swap_total_gib": round(vals["SwapTotal"], 2),
            "swap_used_gib": round(vals["SwapTotal"] - vals["SwapFree"], 2),
        }
    except (OSError, KeyError, ValueError, IndexError):
        return None


class SwapHistory:
    """Swap-used samples taken when the health view is opened; growth over 15 minutes."""

    def __init__(self) -> None:
        self._samples: collections.deque[tuple[float, float]] = collections.deque(maxlen=512)
        self._lock = threading.Lock()

    def add(self, used_gib: float, now: float | None = None) -> float | None:
        t = time.monotonic() if now is None else now
        with self._lock:
            self._samples.append((t, used_gib))
            window = [u for (ts, u) in self._samples if t - ts <= reference.SWAP_GROWTH_WINDOW_S]
        return round(window[-1] - window[0], 2) if len(window) > 1 else None


def memory(meminfo: dict[str, float] | None, swap_growth: float | None, snapshot: dict) -> dict:
    """Pool state vs ADR 0002, plus per-line footprints from a fresh/stale operator snapshot."""
    footprints: dict[str, float | None] = {}
    snap_data = (snapshot or {}).get("data") or {}
    containers = (snap_data.get("memory") or {}).get("containers") or {}
    for name, c in containers.items():
        footprints[name] = c.get("footprint_gib") if isinstance(c, dict) else None
    lines = []
    for line in reference.BUDGET_LINES:
        used = [footprints.get(s) for s in line["services"]]
        known = [u for u in used if isinstance(u, int | float)]
        total = round(sum(known), 2) if known else None
        lines.append(
            {
                **line,
                "footprint_gib": total,
                "over_alert": total is not None
                and total > line["cap_gib"] * reference.SERVICE_CAP_ALERT_SHARE,
            }
        )
    resident = [x["footprint_gib"] for x in lines if x["resident"] and x["footprint_gib"]]
    out: dict[str, Any] = {
        "envelope_gib": reference.ENVELOPE_GIB,
        "headroom_gib": reference.HEADROOM_GIB,
        "alert_mem_available_gib": reference.ALERT_MEM_AVAILABLE_GIB,
        "lines": lines,
        "resident_footprint_gib": round(sum(resident), 2) if resident else None,
        "footprints_from": "snapshot" if containers else None,
        "host": meminfo,
        "swap_growth_15min_gib": swap_growth,
    }
    if meminfo is None:
        out["status"] = UNKNOWN
    elif meminfo["mem_available_gib"] < reference.ALERT_MEM_AVAILABLE_GIB or (
        swap_growth is not None and swap_growth > 0
    ):
        out["status"] = "alert"
    else:
        out["status"] = "ok"
    return out


async def services(app_state: Any, http_probe: HttpProbe = _http_status) -> list[dict[str, Any]]:
    from sqlalchemy import text

    out: list[dict[str, Any]] = []
    try:
        async with app_state.engine.connect() as conn:
            ok = (await asyncio.wait_for(conn.execute(text("SELECT 1")), 2.0)).scalar_one() == 1
        out.append({"name": "clinic-postgres", "status": UP if ok else DOWN, "detail": "select_1"})
    except Exception:  # noqa: BLE001
        out.append({"name": "clinic-postgres", "status": DOWN, "detail": "unreachable"})
    try:
        pong = bool(await asyncio.wait_for(app_state.valkey.ping(), 1.0))
        out.append({"name": "clinic-valkey", "status": UP if pong else DOWN, "detail": "ping"})
    except Exception:  # noqa: BLE001
        out.append({"name": "clinic-valkey", "status": DOWN, "detail": "unreachable"})
    out.append({"name": "clinic-backend", "status": UP, "detail": "serving_this_page"})
    probes = await asyncio.gather(
        *(asyncio.to_thread(probe_http, n, http_probe) for n in HTTP_PROBES)
    )
    out.extend(probes)
    out.extend(
        {"name": n, "status": NOT_PROBED, "detail": why} for n, why in NOT_PROBED_SERVICES.items()
    )
    return out


def egress_from_endpoints(endpoints: list[dict[str, Any]]) -> dict[str, Any]:
    """clinic-egress is the only path to DGX-4: reachable if any endpoint answered at all."""
    fresh = [e for e in endpoints if e.get("state") not in (UNKNOWN, STALE)]
    if not fresh:
        if any(e.get("state") == STALE for e in endpoints):  # H-1: no "up" from old results
            return {"name": "clinic-egress", "status": STALE, "detail": "dgx4_checks_stale"}
        return {"name": "clinic-egress", "status": UNKNOWN, "detail": "not_checked"}
    answered = any(
        e.get("reason") not in ("unreachable", "check_failed", "not_checked") for e in fresh
    )
    return {
        "name": "clinic-egress",
        "status": UP if answered else DOWN,
        "detail": "derived_from_dgx4_checks",
    }


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def config_warnings(load: Callable[[], Any] | None = None) -> list[dict[str, str]]:
    """Configuration that patients would notice. Never raises: a failed read is a warning too."""
    try:
        from services.safety.config import load_config

        cfg = (load or load_config)()
        if cfg.clinic_phone_is_placeholder:
            return [{"code": "clinic_phone_placeholder", "setting": "CLINIC_PHONE"}]
        return []
    except Exception:  # noqa: BLE001
        return [{"code": "safety_config_unreadable", "setting": "CLINIC_SAFETY_CONFIG"}]
