"""Shared database fixtures.

DB tests run against the clinic-postgres container (deploy/compose.yaml). Each pytest session
creates a throwaway database `clinic_test_<pid>`, migrates it to head, and drops it at the end.
If Postgres is not reachable the DB tests FAIL (they are never silently skipped: a safety
control only counts as verified when its test runs and passes).
"""

from __future__ import annotations

import itertools
import json
import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg import sql

from scripts.db.bootstrap import apply_seed_profile, ensure_database, ensure_roles, migrate
from services.api.security import hash_password, new_session_token, token_sha256
from services.api.settings import Settings, get_settings

_counter = itertools.count(1)

# The in-memory safety-core kit fixture (tests/safety_kit.py) is available to every test.
pytest_plugins = [
    "tests.safety_kit",
    "tests.frontdesk.fixtures",
    "tests.chat.fixtures",
    "tests.visit_summary.fixtures",
]


@pytest.fixture(scope="session")
def settings() -> Settings:
    return get_settings()


def _admin_conn(settings: Settings) -> psycopg.Connection:
    try:
        return psycopg.connect(
            **settings.conn_kwargs("superuser", "postgres"), autocommit=True, connect_timeout=5
        )
    except psycopg.OperationalError as exc:
        pytest.fail(
            "Postgres is not reachable. Start it with `docker compose -f deploy/compose.yaml up -d`"
            f" and run `uv run python -m scripts.db.bootstrap` ({type(exc).__name__})",
            pytrace=False,
        )


def _drop_database(settings: Settings, name: str) -> None:
    with _admin_conn(settings) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (name,)
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))


@pytest.fixture(scope="session")
def fresh_db(settings: Settings) -> Iterator[callable]:
    """Factory: create an empty database with service-role CONNECT grants. Dropped at the end."""
    created: list[str] = []
    _admin_conn(settings).close()
    ensure_roles(settings)

    def make(prefix: str) -> str:
        name = f"{prefix}_{os.getpid()}"
        _drop_database(settings, name)
        ensure_database(settings, name)
        created.append(name)
        return name

    yield make
    for name in created:
        _drop_database(settings, name)


@pytest.fixture(scope="session")
def test_db(settings: Settings, fresh_db) -> str:
    name = fresh_db("clinic_test")
    migrate(settings, name)
    # Dev/test databases carry the seed profile (tests/db/test_seed_path.py exercises it).
    # The production profile is checked separately in tests/db/test_seed_profile.py.
    apply_seed_profile(settings, name)
    # Tests stand in for the Phase 5 part 2 guard service: register the selected guard model
    # (ADR 0004) as a known stage-1 verdict source. Production registers it in part 2.
    with _connect(settings, "superuser", name) as conn:
        conn.execute(
            "INSERT INTO guard_models (model_id, note) VALUES ('Qwen3Guard-Gen-4B', 'tests') "
            "ON CONFLICT DO NOTHING"
        )
    return name


@pytest.fixture(scope="session")
def population_db(settings: Settings, fresh_db, tmp_path_factory) -> str:
    """A database with the small synthetic population loaded (ADR 0011)."""
    from datasets.synthetic.generator.core import Generator
    from datasets.synthetic.generator.load import load

    name = fresh_db("clinic_pop")
    migrate(settings, name)
    apply_seed_profile(settings, name)
    out = tmp_path_factory.mktemp("population_small")
    Generator("small").run(out)
    with psycopg.connect(**settings.conn_kwargs("superuser", name)) as conn:
        load(conn, out)
    return name


@pytest.fixture
def population_db_conn(settings: Settings, population_db: str) -> Iterator[psycopg.Connection]:
    with _connect(settings, "superuser", population_db) as conn:
        yield conn


def _connect(settings: Settings, role: str, db: str, autocommit: bool = True) -> psycopg.Connection:
    return psycopg.connect(
        **settings.conn_kwargs(role, db),  # type: ignore[arg-type]
        autocommit=autocommit,
        options="-c search_path=clinic",
    )


@pytest.fixture
def su(settings: Settings, test_db: str) -> Iterator[psycopg.Connection]:
    with _connect(settings, "superuser", test_db) as conn:
        yield conn


@pytest.fixture
def app_conn(settings: Settings, test_db: str) -> Iterator[psycopg.Connection]:
    with _connect(settings, "app", test_db) as conn:
        yield conn


@pytest.fixture
def worker_conn(settings: Settings, test_db: str) -> Iterator[psycopg.Connection]:
    with _connect(settings, "worker", test_db) as conn:
        yield conn


@pytest.fixture
def tx_su(settings: Settings, test_db: str) -> Iterator[psycopg.Connection]:
    """Superuser connection inside a transaction that is always rolled back (for tampering)."""
    with _connect(settings, "superuser", test_db, autocommit=False) as conn:
        yield conn
        conn.rollback()


_PASSWORD_HASH_CACHE: dict[str, str] = {}


@dataclass(frozen=True)
class Actor:
    id: uuid.UUID
    role: str
    token: str


class Factory:
    """Creates synthetic rows as the superuser (setup only; tests act as the service roles)."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn

    def user(self, role: str) -> Actor:
        if "pw" not in _PASSWORD_HASH_CACHE:
            _PASSWORD_HASH_CACHE["pw"] = hash_password("synthetic-test-password")
        n = next(_counter)
        patient_id = self.patient() if role == "patient" else None
        uid = self.conn.execute(
            "INSERT INTO users (username, password_hash, role, display_name, patient_id) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (
                f"t{role.replace('_', '')}{n}-{os.getpid()}",
                _PASSWORD_HASH_CACHE["pw"],
                role,
                f"Test {role}",
                patient_id,
            ),
        ).fetchone()[0]
        token = new_session_token()
        self.conn.execute(
            "INSERT INTO auth_sessions (user_id, token_sha256, expires_at) VALUES (%s, %s, %s)",
            (uid, token_sha256(token), datetime.now(UTC) + timedelta(hours=1)),
        )
        return Actor(uid, role, token)

    def patient(self) -> uuid.UUID:
        n = next(_counter)
        return self.conn.execute(
            "INSERT INTO patients (mrn, given_name, family_name, date_of_birth) "
            "VALUES (%s, 'Test', 'Synthetic', '1990-01-01') RETURNING id",
            (f"SYN-T{os.getpid()}-{n}",),
        ).fetchone()[0]

    def encounter(self, patient_id: uuid.UUID) -> uuid.UUID:
        provider = self.conn.execute(
            "INSERT INTO providers (display_name, specialty) VALUES ('Dr Test', 'gp') RETURNING id"
        ).fetchone()[0]
        return self.conn.execute(
            "INSERT INTO encounters (patient_id, provider_id) VALUES (%s, %s) RETURNING id",
            (patient_id, provider),
        ).fetchone()[0]

    def template(self) -> uuid.UUID:
        n = next(_counter)
        return self.conn.execute(
            "INSERT INTO templates (key, purpose) VALUES (%s, 'test') RETURNING id",
            (f"test.tpl_{os.getpid()}_{n}",),
        ).fetchone()[0]


def template_version_values(
    en: str = "Your appointment is on {date}.",
    slots: dict[str, str] | None = None,
    channels: tuple[str, ...] = ("chat",),
    phi_level: str = "none",
) -> dict[str, object]:
    """Columns of a valid template version (ADR 0013): forms in EN + UR (Urdu script display,
    Devanagari TTS) using exactly the declared slots; `body` is the EN display form."""
    slots = {"date": "date"} if slots is None else slots
    marks = " ".join("{" + name + "}" for name in slots)
    forms = {
        "en": {"display": en, "tts": en},
        "ur": {"display": f"آپ کی معلومات {marks}".strip(), "tts": f"आप की मालूमात {marks}".strip()},
    }
    return {
        "body": en,
        "slot_schema": json.dumps(slots),
        "forms": json.dumps(forms, ensure_ascii=False),
        "channels": list(channels),
        "phi_level": phi_level,
    }


@pytest.fixture
def factory(su: psycopg.Connection) -> Factory:
    return Factory(su)


AI_PROVENANCE = {
    "origin": "ai",
    "model_id": "Qwen3-4B-Instruct-2507-FP8",
    "prompt_version": "test-v1",
    "source_links": json.dumps([{"kind": "transcript_span", "ref": "synthetic:0-10"}]),
}
