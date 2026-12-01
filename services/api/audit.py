"""Append to the hash-chained audit_log (CLAUDE.md rule 4).

The database assigns seq, occurred_at, prev_hash and hash. AI outputs MUST pass model_id,
prompt_version and source_links (the database rejects an 'ai' entry without them).
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_INSERT = text(
    """
    INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, patient_id,
                           model_id, prompt_version, source_links, details)
    VALUES (:actor_type, :actor_id, :action, :entity_type, :entity_id, :patient_id,
            :model_id, :prompt_version, CAST(:source_links AS jsonb), CAST(:details AS jsonb))
    """
)


async def append_audit(
    session: AsyncSession,
    *,
    actor_type: str,
    actor_id: str,
    action: str,
    entity_type: str,
    entity_id: str | None = None,
    patient_id: uuid.UUID | None = None,
    model_id: str | None = None,
    prompt_version: str | None = None,
    source_links: list[dict[str, Any]] | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    await session.execute(
        _INSERT,
        {
            "actor_type": actor_type,
            "actor_id": actor_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "patient_id": patient_id,
            "model_id": model_id,
            "prompt_version": prompt_version,
            "source_links": None if source_links is None else json.dumps(source_links),
            "details": json.dumps(details or {}),
        },
    )
