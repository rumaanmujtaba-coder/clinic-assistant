"""Admin dashboard API (Phase 13). Admin role only; read-only; every view audited.

    GET /admin/operations   today's and this week's operations
    GET /admin/ai-quality   classifier / guard B / fail-safe hand-offs / templates / eval headline
    GET /admin/health       services, DGX-4 pin checks, limiter, memory, audit chain, residual risks
                            and configuration warnings (clinic phone placeholder, A-5)

The only write is the audit row of the view itself (`admin.view`, the view name, no parameters).
Responses carry counts, ids, labels and timestamps; never message text, patient details or secrets.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from services.admin import files, health, metrics, reference
from services.api.audit import append_audit
from services.api.auth import CurrentUser, require_roles
from services.api.db import get_session

router = APIRouter(prefix="/admin", tags=["admin"])
Admin = Annotated[CurrentUser, Depends(require_roles("admin"))]
Session = Annotated[AsyncSession, Depends(get_session)]


def clock() -> dt.datetime:
    """Injectable 'now' (tests override this dependency)."""
    return dt.datetime.now(dt.UTC)


Now = Annotated[dt.datetime, Depends(clock)]


async def _audit_view(session: AsyncSession, user: CurrentUser, view: str) -> None:
    await append_audit(
        session,
        actor_type="user",
        actor_id=str(user.id),
        action="admin.view",
        entity_type="admin_view",
        entity_id=view,
        details={"role": user.role},
    )
    await session.commit()


def _state(request: Request, name: str, factory: Any) -> Any:
    obj = getattr(request.app.state, name, None)
    if obj is None:
        obj = factory()
        setattr(request.app.state, name, obj)
    return obj


@router.get("/operations")
async def operations(user: Admin, session: Session, now: Now) -> dict[str, Any]:
    await _audit_view(session, user, "operations")
    return {"generated_at": now.isoformat(), **await metrics.operations(session, now)}


@router.get("/ai-quality")
async def ai_quality(user: Admin, session: Session, now: Now) -> dict[str, Any]:
    await _audit_view(session, user, "ai_quality")
    snap = files.load_snapshot(now)
    data = snap.pop("data") or {}
    audit = data.get("audit") or {}
    return {
        "generated_at": now.isoformat(),
        **await metrics.ai_quality(session, now),
        # Per-decision counts live only in audit_log (INSERT-only for the backend, H15-C1): they
        # come from the operator snapshot, labelled with its time.
        "from_audit_snapshot": {
            **snap,
            "inbound_checked_by_day": audit.get("inbound_checked_by_day"),
            "escalations_raised_by_day": audit.get("escalations_raised_by_day"),
            "constrained_replies": audit.get("constrained_replies"),
        },
        "eval": files.latest_eval_headline(),
    }


@router.get("/health")
async def system_health(request: Request, user: Admin, session: Session, now: Now) -> dict:
    await _audit_view(session, user, "health")
    st = request.app.state
    pins = _state(request, "admin_endpoint_pins", health.EndpointPins)
    swap = _state(request, "admin_swap_history", health.SwapHistory)
    http_probe = getattr(st, "admin_http_probe", None) or health._http_status
    meminfo_reader = getattr(st, "admin_meminfo", None) or health.read_meminfo

    endpoints = await asyncio.to_thread(pins.check)
    services = await health.services(st, http_probe)
    services.insert(4, health.egress_from_endpoints(endpoints))
    snap = files.load_snapshot(now)
    data = snap.get("data") or {}
    mem = meminfo_reader()
    growth = swap.add(mem["swap_used_gib"]) if mem else None
    chain = data.get("audit_chain")
    return {
        "generated_at": now.isoformat(),
        "services": services,
        "host_containers": (data.get("containers") or None),
        "endpoints": endpoints,
        "limiter": health.limiter_stats(),
        "memory": health.memory(mem, growth, snap),
        "audit_chain": {
            "state": snap["state"],
            "generated_at": snap.get("generated_at"),
            "age_s": snap.get("age_s"),
            "refresh_command": snap["refresh_command"],
            "result": chain,
        },
        "residual_risks": list(reference.RESIDUAL_RISKS),
        # A-5: e.g. the clinic phone is still the placeholder (shown as a warning banner)
        "config_warnings": health.config_warnings(),
    }
