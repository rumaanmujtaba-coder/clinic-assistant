"""Clinician Q&A API (Phase 11). Roles: clinician and nurse ONLY (every route).

- `GET  /qa/patients?q=`                         patient picker (max 20)
- `POST /qa/patients/{patient_id}/open`          select ONE patient; builds/loads its index
- `POST /qa/ask` {patient_id, question}          Server-Sent Events: token*, final | error
- `GET  /qa/patients/{patient_id}/records/{table}/{record_id}`  source record (effective only)
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from services.api.auth import CurrentUser, require_roles
from services.frontdesk.api import Conn
from services.qa.records import search_patients
from services.qa.service import QAError, QAService

router = APIRouter(prefix="/qa", tags=["qa"])
Clinical = Annotated[CurrentUser, Depends(require_roles("clinician", "nurse"))]


class QAProvider:
    """Builds the shared-model clients and a sync Valkey client lazily (no call at startup)."""

    def __init__(self, build: Callable[[Request], QAService] | None = None) -> None:
        self._build = build
        self._svc: QAService | None = None
        self._lock = threading.Lock()

    def get(self, request: Request) -> QAService:
        with self._lock:
            if self._svc is None:
                self._svc = (self._build or _default_build)(request)
            return self._svc


def _default_build(request: Request) -> QAService:
    import redis

    from services.qa.models import build_shared
    from services.staff_messages.guard import _BoundedRecorder

    s = request.app.state.settings
    kv = redis.Redis(
        host=s.clinic_valkey_host,
        port=s.clinic_valkey_port,
        password=s.valkey_password.get_secret_value() or None,
        socket_timeout=0.5,
        socket_connect_timeout=0.5,
    )
    try:
        models, _ = build_shared(_BoundedRecorder())
    except Exception:  # noqa: BLE001 - no models: every ask fails closed (llm_unavailable)
        models = None
    return QAService(models, kv)


def _svc(request: Request) -> QAService:
    provider = getattr(request.app.state, "qa_provider", None)
    if provider is None:
        provider = request.app.state.qa_provider = QAProvider()
    return provider.get(request)


def _connector(request: Request) -> Callable[[], psycopg.Connection]:
    settings = request.app.state.settings

    def connect() -> psycopg.Connection:
        return psycopg.connect(
            **settings.conn_kwargs("app", request.app.state.db_name),  # type: ignore[arg-type]
            autocommit=True,
            options="-c search_path=clinic -c statement_timeout=15000",
            connect_timeout=5,
        )

    return connect


_HTTP = {"not_found": status.HTTP_404_NOT_FOUND, "patient_not_open": status.HTTP_409_CONFLICT}


@router.get("/patients")
def patients(conn: Conn, _: Clinical, q: str = "") -> list[dict[str, Any]]:
    return search_patients(conn, q[:80])


@router.post("/patients/{patient_id}/open")
def open_patient(patient_id: str, request: Request, conn: Conn, user: Clinical) -> dict:
    try:
        return _svc(request).open_patient(conn, str(user.id), patient_id)
    except ValueError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found") from None
    except QAError as exc:
        raise HTTPException(_HTTP.get(exc.code, 400), exc.code) from None


class AskIn(BaseModel):
    patient_id: str = Field(min_length=1, max_length=64)
    question: str = Field(min_length=1, max_length=1000)


def _sse(events: Iterator[tuple[str, dict]]) -> Iterator[bytes]:
    try:
        for name, data in events:
            yield f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()
    except Exception:  # noqa: BLE001 - never a partial answer without a terminal event
        yield b'event: error\ndata: {"code": "internal", "message": "Internal error."}\n\n'


@router.post("/ask")
def ask(body: AskIn, request: Request, user: Clinical) -> StreamingResponse:
    events = _svc(request).ask(
        _connector(request), str(user.id), user.role, body.patient_id, body.question
    )
    return StreamingResponse(
        _sse(events),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/patients/{patient_id}/records/{table}/{record_id}")
def record(
    patient_id: str, table: str, record_id: str, request: Request, conn: Conn, user: Clinical
) -> dict:
    try:
        return _svc(request).record(conn, str(user.id), patient_id, table, record_id)
    except ValueError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found") from None
    except QAError as exc:
        raise HTTPException(_HTTP.get(exc.code, 400), exc.code) from None
