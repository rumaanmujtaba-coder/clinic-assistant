"""Clinic Assistant backend (FastAPI).

    uv run uvicorn services.api.main:app --host 127.0.0.1 --port 28080 --no-access-log

No outbound network calls at runtime; no hosted AI (CLAUDE.md rule 5).
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import redis.asyncio as redis_async
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from services.admin import api as admin_api
from services.api import auth, escalations
from services.api.db import make_engine
from services.api.log import configure_logging, log_event
from services.api.settings import Settings, get_settings
from services.chat import api as chat_api
from services.chat.models import ChatModelProvider
from services.frontdesk import api as frontdesk_api
from services.models.shared import autostart_process_monitor
from services.qa import api as qa_api
from services.staff_messages import api as staff_messages_api
from services.staff_messages import quick_replies as staff_quick_replies
from services.staff_messages.guard import StaffGuardProvider
from services.triage import api as triage_api
from services.visit_summary import api as visit_summary_api


def create_app(settings: Settings | None = None, db_name: str | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings, db_name)
        app.state.settings = settings
        app.state.db_name = db_name
        # Guard B for staff-written messages (ADR 0022): built lazily on the first message, so
        # startup makes no model call; unavailable = blocked (fail closed).
        app.state.staff_guard_provider = StaffGuardProvider()
        # Patient chat models (ADR 0023): built lazily on the first turn; unavailable = fail safe.
        app.state.chat_model_provider = ChatModelProvider()
        # Clinician Q&A (Phase 11): shared models + Valkey built lazily on first use.
        app.state.qa_provider = qa_api.QAProvider()
        # After-visit summary drafting (ADR 0034): the shared 30B, built lazily on first draft.
        app.state.avs_drafter_provider = visit_summary_api.DrafterProvider()
        # H-1: the shared-endpoint identity check runs from startup and every 180 s, not only
        # after the first chat turn. Non-blocking; on only where compose sets the env flag.
        app.state.endpoint_monitor = autostart_process_monitor()
        app.state.engine = engine
        app.state.sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
        app.state.valkey = redis_async.Redis(
            host=settings.clinic_valkey_host,
            port=settings.clinic_valkey_port,
            password=settings.valkey_password.get_secret_value() or None,
            socket_timeout=0.5,
            socket_connect_timeout=0.5,
        )
        try:
            yield
        finally:
            await app.state.valkey.aclose()
            await engine.dispose()

    app = FastAPI(title="Clinic Assistant API", version="0.1.0", lifespan=lifespan)
    app.include_router(auth.router)
    app.include_router(escalations.router)
    app.include_router(frontdesk_api.public)
    app.include_router(frontdesk_api.patient)
    app.include_router(frontdesk_api.frontdesk)
    app.include_router(staff_messages_api.staff)
    app.include_router(staff_messages_api.patient)
    app.include_router(staff_quick_replies.staff)
    app.include_router(chat_api.patient)
    app.include_router(chat_api.staff)
    app.include_router(triage_api.router)
    app.include_router(qa_api.router)
    app.include_router(admin_api.router)
    app.include_router(visit_summary_api.router)
    app.include_router(visit_summary_api.patient)

    @app.middleware("http")
    async def access_log(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # Route template only (never the raw path or query string): ids and timings, no text.
        start = time.perf_counter()
        response = await call_next(request)
        route = request.scope.get("route")
        log_event(
            "http.request",
            route=getattr(route, "path", "/unmatched"),
            http_method=request.method.lower(),
            http_status=response.status_code,
            duration_ms=round((time.perf_counter() - start) * 1000, 1),
        )
        return response

    @app.get("/health")
    async def health(request: Request) -> JSONResponse:
        db_ok = False
        try:
            async with request.app.state.engine.connect() as conn:
                db_ok = (await conn.execute(text("SELECT 1"))).scalar_one() == 1
        except Exception:  # noqa: BLE001 - health reports, never raises
            db_ok = False
        try:
            valkey_ok = bool(await request.app.state.valkey.ping())
        except Exception:  # noqa: BLE001
            valkey_ok = False
        # Valkey is ephemeral: losing it degrades live sessions but the system stays up.
        body = {
            "status": "ok" if db_ok and valkey_ok else ("degraded" if db_ok else "down"),
            "db": "ok" if db_ok else "down",
            "valkey": "ok" if valkey_ok else "down",
        }
        return JSONResponse(body, status_code=200 if db_ok else 503)

    return app


app = create_app()
