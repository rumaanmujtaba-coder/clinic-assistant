"""System health for the admin dashboard. Every probe is read-only, bounded and never raises.

- Our services: Postgres (SELECT 1 on the app session), Valkey (PING), the backend itself, and
  HTTP `/health` of the gateway and the speech services (0.5 s timeout). A failed probe shows the
  service as `down` / `unreachable`; the page still renders (graceful degradation).
- The 4B pair (clinic-llm, clinic-guard) and the standalone 30B/embed/rerank are OFF by default
  (ADR 0016, standalone profiles) and are NEVER probed from here (CLAUDE.md rule 15).
- DGX-4 shared endpoints: the existing identity/version-pin check (`EndpointMonitor`, ADR 0016 §3
  / ADR 0020 §3: GET /v1/models and /version, no inference), cached for 60 s.
- The client-side limiter (ADR 0020 §8): queue depth, in flight, rejections since start.
- Memory: /proc/meminfo against the ADR 0002 envelope; per-service footprints come from the
  operator snapshot (the backend cannot see other containers).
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

UP, DOWN, NOT_PROBED, UNKNOWN = "up", "down", "not_probed", "unknown"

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
ENDPOINT_CACHE_S = 60.0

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


class EndpointPinCache:
    """Runs the existing version-pin check at most once per ENDPOINT_CACHE_S (thread-safe)."""

    def __init__(self, monitor_factory: Callable[[], Any] | None = None) -> None:
        self._factory = monitor_factory
        self._monitor: Any = None
        self._lock = threading.Lock()
        self._at = 0.0
        self._result: list[dict[str, Any]] | None = None

    def _make(self) -> Any:
        if self._factory is not None:
            return self._factory()
        from services.models.shared import CHAT, EMBED, RERANK, EndpointMonitor

        return EndpointMonitor((CHAT, EMBED, RERANK))

    def check(self) -> list[dict[str, Any]]:
        with self._lock:
            if self._result is not None and time.monotonic() - self._at < ENDPOINT_CACHE_S:
                return self._result
            try:
                if self._monitor is None:
                    self._monitor = self._make()
                statuses = self._monitor.check_all()
                result = []
                for st in statuses.values():
                    d = asdict(st)
                    d["checked_at"] = st.checked_at.isoformat() if st.checked_at else None
                    d["pin_ok"] = st.reason == "ok"
                    result.append(d)
            except Exception:  # noqa: BLE001
                result = [{"name": "shared", "state": UNKNOWN, "reason": "check_failed",
                           "pin_ok": False}]  # fmt: skip
            self._result, self._at = result, time.monotonic()
            return result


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
    if not endpoints or all(e.get("state") == UNKNOWN for e in endpoints):
        return {"name": "clinic-egress", "status": UNKNOWN, "detail": "not_checked"}
    answered = any(e.get("reason") not in ("unreachable", "check_failed") for e in endpoints)
    return {
        "name": "clinic-egress",
        "status": UP if answered else DOWN,
        "detail": "derived_from_dgx4_checks",
    }


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.UTC)
