"""Database engine (clinic_app role) and per-request sessions."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from services.api.settings import Settings


def make_engine(settings: Settings, db: str | None = None) -> AsyncEngine:
    return create_async_engine(
        settings.sqlalchemy_url("app", db),
        pool_size=5,
        max_overflow=5,
        pool_pre_ping=True,
        connect_args={"options": "-c search_path=clinic -c statement_timeout=15000"},
    )


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    maker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with maker() as session:
        yield session
