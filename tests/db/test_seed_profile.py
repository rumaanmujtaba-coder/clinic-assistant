"""The seed-only transition path is a separate profile, never present in production (ADR 0010 §9).

`clinic.seed_transition` approves artifacts in bulk for the synthetic population (ADR 0011). It is
operator-only, but it is still an extra privileged approval path, so it must not exist in a
production database at all. Production = `alembic upgrade head` with no seed profile.
"""

from __future__ import annotations

import re

import psycopg
import pytest
from alembic import command
from alembic.config import Config

from scripts.db.bootstrap import (
    SEED_SQL_DIR,
    SeedProfileRefused,
    apply_seed_profile,
    migrate,
    remove_seed_profile,
)
from services.api.settings import REPO, Settings

SIGNATURE = "clinic.seed_transition(text, text, uuid[], uuid[], timestamptz[])"
CREATE_RE = re.compile(r"CREATE\s+(OR\s+REPLACE\s+)?FUNCTION\s+(clinic\.)?seed_transition", re.I)


def _has_seed_function(settings: Settings, db: str) -> bool:
    with psycopg.connect(**settings.conn_kwargs("superuser", db)) as conn:
        return conn.execute("SELECT to_regprocedure(%s) IS NOT NULL", (SIGNATURE,)).fetchone()[0]


@pytest.mark.safety
def test_production_chain_never_creates_seed_transition() -> None:
    """Static: no file of the production migration chain creates the function."""
    chain = REPO / "services" / "api" / "migrations"
    offenders = [
        p.relative_to(REPO)
        for p in [*(chain / "sql").glob("*.sql"), *(chain / "versions").glob("*.py")]
        if CREATE_RE.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == []
    # ... and the seed profile file is the one place that does.
    assert CREATE_RE.search((SEED_SQL_DIR / "seed_transition_up.sql").read_text(encoding="utf-8"))


@pytest.mark.safety
def test_production_profile_database_has_no_seed_transition(settings: Settings, fresh_db) -> None:
    """Dynamic: a database migrated with the production profile (head only) lacks the function."""
    db = fresh_db("clinic_prodprofile")
    migrate(settings, db)
    assert not _has_seed_function(settings, db)
    # The seed profile adds it, and removing the profile takes it away again.
    apply_seed_profile(settings, db)
    assert _has_seed_function(settings, db)
    remove_seed_profile(settings, db)
    assert not _has_seed_function(settings, db)


@pytest.mark.safety
def test_seed_profile_is_refused_in_production(settings: Settings) -> None:
    prod = settings.model_copy(update={"clinic_deploy_profile": "production"})
    # Refused before any connection is made (the database name does not even exist).
    with pytest.raises(SeedProfileRefused):
        apply_seed_profile(prod, "no_such_database_for_seed_test")


def test_upgrade_to_head_drops_pre_split_seed_function(settings: Settings, fresh_db) -> None:
    """Databases migrated before the split (0002 used to create it) lose it at 0004."""
    db = fresh_db("clinic_presplit")
    cfg = Config(str(REPO / "services" / "api" / "alembic.ini"))
    cfg.attributes["url"] = settings.sqlalchemy_url("superuser", db)
    command.upgrade(cfg, "0003")
    apply_seed_profile(settings, db)  # the state 0002 used to leave behind
    assert _has_seed_function(settings, db)
    command.upgrade(cfg, "head")
    assert not _has_seed_function(settings, db)
