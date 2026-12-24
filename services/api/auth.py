"""Authentication (argon2id + opaque session tokens) and role-based access control.

Roles: patient, front_desk, nurse, clinician, admin. Roles are enforced here AND, for approvals
and escalation resolution, again inside the database (the SECURITY DEFINER functions resolve the
actor from the session token themselves).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from services.api.audit import append_audit
from services.api.db import get_session
from services.api.log import log_event
from services.api.security import new_session_token, token_sha256, verify_password

Role = Literal["patient", "front_desk", "nurse", "clinician", "admin"]
ROLES: tuple[Role, ...] = ("patient", "front_desk", "nurse", "clinician", "admin")
STAFF_ROLES: tuple[Role, ...] = ("front_desk", "nurse", "clinician", "admin")

router = APIRouter(prefix="/auth", tags=["auth"])
_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    username: str
    role: Role
    display_name: str
    patient_id: uuid.UUID | None
    token: str  # passed to DB functions that re-check the actor; never logged


class LoginIn(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class LoginOut(BaseModel):
    token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_at: datetime
    role: Role


class MeOut(BaseModel):
    id: uuid.UUID
    username: str
    role: Role
    display_name: str


# L-2 (ADR 0039 §5): after LOCK_AFTER failed sign-ins for one username within LOCK_WINDOW, that
# username is locked until the oldest of them is LOCK_WINDOW old. Counted from the append-only
# audit log (by the sha256 of the username, so unknown usernames lock the same way and nothing
# reveals whether an account exists). A successful sign-in or a password reset starts the count
# again. While locked the password is not even checked. The gateway also rate-limits sign-in
# requests on the LAN origin.
LOCK_AFTER = 5
LOCK_WINDOW = timedelta(minutes=15)

_LOCKED = HTTPException(
    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
    detail="locked",
    headers={"Retry-After": str(int(LOCK_WINDOW.total_seconds()))},
)


async def _recent_failures(session: AsyncSession, username_sha: str, user_id: object) -> int:
    # SECURITY DEFINER (migration 0026): the backend role cannot read the audit log itself.
    return (
        await session.execute(
            text("SELECT clinic.login_failures_recent(:h, :uid, :win)"),
            {"h": username_sha, "win": int(LOCK_WINDOW.total_seconds()), "uid": str(user_id or "")},
        )
    ).scalar_one()


_UNAUTHORISED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="invalid credentials",
    headers={"WWW-Authenticate": "Bearer"},
)


@router.post("/login", response_model=LoginOut)
async def login(
    body: LoginIn, request: Request, session: Annotated[AsyncSession, Depends(get_session)]
) -> LoginOut:
    row = (
        await session.execute(
            text("SELECT id, password_hash, role, is_active FROM users WHERE username = :u"),
            {"u": body.username.lower()},
        )
    ).one_or_none()
    uname_sha = token_sha256(body.username.lower())
    if await _recent_failures(session, uname_sha, row.id if row else None) >= LOCK_AFTER:
        await append_audit(
            session,
            actor_type="system",
            actor_id="api",
            action="auth.login_locked",
            entity_type="user",
            entity_id=str(row.id) if row else None,
            details={"username_sha256": uname_sha},
        )
        await session.commit()
        log_event("auth.login_locked", user_id=row.id if row else None)
        raise _LOCKED
    ok = verify_password(row.password_hash if row else None, body.password)
    if not row or not ok or not row.is_active:
        await append_audit(
            session,
            actor_type="system",
            actor_id="api",
            action="auth.login_failed",
            entity_type="user",
            entity_id=str(row.id) if row else None,
            details={"username_sha256": uname_sha},
        )
        await session.commit()
        log_event("auth.login_failed", user_id=row.id if row else None)
        raise _UNAUTHORISED

    token = new_session_token()
    ttl = timedelta(minutes=request.app.state.settings.clinic_session_ttl_minutes)
    expires_at = datetime.now(UTC) + ttl
    session_id = (
        await session.execute(
            text(
                "INSERT INTO auth_sessions (user_id, token_sha256, expires_at) "
                "VALUES (:uid, :th, :exp) RETURNING id"
            ),
            {"uid": row.id, "th": token_sha256(token), "exp": expires_at},
        )
    ).scalar_one()
    await append_audit(
        session,
        actor_type="user",
        actor_id=str(row.id),
        action="auth.login",
        entity_type="auth_session",
        entity_id=str(session_id),
        details={"role": row.role},
    )
    await session.commit()
    log_event("auth.login", user_id=row.id, session_id=session_id, user_role=row.role)
    return LoginOut(token=token, expires_at=expires_at, role=row.role)


async def current_user(
    session: Annotated[AsyncSession, Depends(get_session)],
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> CurrentUser:
    if creds is None or creds.scheme.lower() != "bearer" or not creds.credentials:
        raise _UNAUTHORISED
    row = (
        await session.execute(
            text(
                "SELECT u.id, u.username, u.role, u.display_name, u.patient_id "
                "FROM auth_sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.token_sha256 = :th AND s.revoked_at IS NULL "
                "AND s.expires_at > now() AND u.is_active"
            ),
            {"th": token_sha256(creds.credentials)},
        )
    ).one_or_none()
    if row is None:
        raise _UNAUTHORISED
    return CurrentUser(
        id=row.id,
        username=row.username,
        role=row.role,
        display_name=row.display_name,
        patient_id=row.patient_id,
        token=creds.credentials,
    )


def require_roles(*roles: Role) -> Callable[..., Awaitable[CurrentUser]]:
    unknown = set(roles) - set(ROLES)
    if unknown or not roles:
        raise ValueError(f"unknown roles: {sorted(unknown)}")

    async def dependency(user: Annotated[CurrentUser, Depends(current_user)]) -> CurrentUser:
        if user.role not in roles:
            log_event("auth.forbidden", user_id=user.id, user_role=user.role)
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden")
        return user

    return dependency


@router.get("/me", response_model=MeOut)
async def me(user: Annotated[CurrentUser, Depends(current_user)]) -> MeOut:
    return MeOut(id=user.id, username=user.username, role=user.role, display_name=user.display_name)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    user: Annotated[CurrentUser, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    await session.execute(
        text(
            "UPDATE auth_sessions SET revoked_at = now() "
            "WHERE token_sha256 = :th AND revoked_at IS NULL"
        ),
        {"th": token_sha256(user.token)},
    )
    await append_audit(
        session,
        actor_type="user",
        actor_id=str(user.id),
        action="auth.logout",
        entity_type="user",
        entity_id=str(user.id),
    )
    await session.commit()
