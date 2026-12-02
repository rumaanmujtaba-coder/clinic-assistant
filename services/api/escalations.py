"""Escalation queue and clinician resolution (CLAUDE.md rule 2).

Resolution goes through clinic.resolve_escalation(), which re-checks inside the database that
the session belongs to an active clinician and writes a new row; the escalation never changes.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from psycopg import errors as pg_errors
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from services.api.auth import CurrentUser, require_roles
from services.api.db import get_session
from services.api.log import log_event

router = APIRouter(prefix="/escalations", tags=["escalations"])


class EscalationOut(BaseModel):
    id: uuid.UUID
    patient_id: uuid.UUID | None
    channel: str
    source: str
    severity: str
    reason_codes: list[str]
    raised_at: datetime
    is_open: bool


class ResolveIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


class ResolveOut(BaseModel):
    resolution_id: uuid.UUID


@router.get("/open", response_model=list[EscalationOut])
async def open_escalations(
    _: Annotated[CurrentUser, Depends(require_roles("front_desk", "nurse", "clinician"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[EscalationOut]:
    rows = await session.execute(
        text(
            "SELECT id, patient_id, channel, source, severity, reason_codes, raised_at, is_open "
            "FROM escalation_status WHERE is_open "
            "ORDER BY array_position(ARRAY['emergency', 'urgent', 'review'], severity), raised_at"
        )
    )
    return [EscalationOut(**r._mapping) for r in rows]


@router.post("/{escalation_id}/resolve", response_model=ResolveOut)
async def resolve(
    escalation_id: uuid.UUID,
    body: ResolveIn,
    user: Annotated[CurrentUser, Depends(require_roles("clinician"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ResolveOut:
    try:
        resolution_id = (
            await session.execute(
                text("SELECT resolve_escalation(:eid, :tok, :reason)"),
                {"eid": escalation_id, "tok": user.token, "reason": body.reason},
            )
        ).scalar_one()
        await session.commit()
    except DBAPIError as exc:
        await session.rollback()
        orig = exc.orig
        if isinstance(orig, pg_errors.UniqueViolation):
            raise HTTPException(status.HTTP_409_CONFLICT, "already resolved") from None
        if isinstance(orig, pg_errors.NoDataFound):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not found") from None
        if isinstance(orig, pg_errors.InsufficientPrivilege):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "forbidden") from None
        raise
    log_event("escalation.resolved", escalation_id=escalation_id, user_id=user.id)
    return ResolveOut(resolution_id=resolution_id)
