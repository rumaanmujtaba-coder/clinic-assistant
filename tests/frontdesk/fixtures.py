"""Fixtures for the non-AI front desk (ADR 0021): templates, providers, slots, patients."""

from __future__ import annotations

import datetime as dt
import itertools
import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import psycopg
import pytest
from fastapi.testclient import TestClient

from services.api.main import create_app
from services.frontdesk import identity_web
from services.safety.pg import seed_catalog
from services.safety.templates.registry import TemplateError, load_catalog

KEYS = (
    "booking.appointment_confirmed",
    "booking.confirmed_sms",
    "booking.rescheduled_sms",
    "booking.cancelled_sms",
    "waitlist.offer_sms",
    "identity.otp_code",
    "identity.locked",
)
_n = itertools.count(1)


@pytest.fixture(scope="session")
def fd_templates(settings, test_db) -> None:
    """Approve the front-desk templates in the test database through the seed profile."""
    with psycopg.connect(
        **settings.conn_kwargs("superuser", test_db),
        autocommit=True,
        options="-c search_path=clinic",
    ) as su:
        approver = su.execute(
            "INSERT INTO users (username, password_hash, role, display_name) VALUES "
            "(%s, '$argon2id$v=19$m=65536,t=3,p=4$x$y', 'clinician', 'FD approver') RETURNING id",
            (f"fdapprover-{os.getpid()}",),
        ).fetchone()[0]
        cat = load_catalog()
        for key in KEYS:
            try:
                seed_catalog(su, approver, {key: cat[key]}, deploy_profile="test")
            except TemplateError:
                pass  # another test already moved this key on; it must still be effective
            assert su.execute(
                "SELECT clinic.template_version_effective(tv.id) FROM template_versions tv "
                "JOIN templates t ON t.id = tv.template_id WHERE t.key = %s "
                "AND tv.state = 'approved'",
                (key,),
            ).fetchone()[0], key


@dataclass(frozen=True)
class World:
    provider_id: uuid.UUID
    specialty: str
    slots: list[uuid.UUID]
    patients: list[tuple[uuid.UUID, str, str, dt.date]]  # id, mrn, phone, dob


@pytest.fixture
def world(su, fd_templates) -> World:
    """One provider with 6 future slots (tomorrow+3, clinic time) and 4 patients with phones."""
    n = next(_n)
    specialty = f"spec_{os.getpid()}_{n}"
    pid = su.execute(
        "INSERT INTO providers (display_name, specialty) VALUES ('Dr Test Provider', %s) "
        "RETURNING id",
        (specialty,),
    ).fetchone()[0]
    day = dt.date.today() + dt.timedelta(days=3)
    base = dt.datetime.combine(day, dt.time(9, 0), dt.timezone(dt.timedelta(hours=5)))
    slots = []
    for i in range(6):
        start = base + dt.timedelta(minutes=20 * i)
        slots.append(
            su.execute(
                "INSERT INTO slots (provider_id, starts_at, ends_at) VALUES (%s, %s, %s) "
                "RETURNING id",
                (pid, start, start + dt.timedelta(minutes=20)),
            ).fetchone()[0]
        )
    patients = []
    for i in range(4):
        mrn = f"SYN-FD{os.getpid()}-{n}-{i}"
        # n % 100 collided once a run made >100 worlds (ADR 0036); still +9200 + 8 digits
        phone = f"+9200{os.getpid() % 10000:04d}{n % 1000:03d}{i}"
        dob = dt.date(1980 + i, 1 + i, 10 + i)
        p = su.execute(
            "INSERT INTO patients (mrn, given_name, family_name, date_of_birth, phone) "
            "VALUES (%s, 'Syn', %s, %s, %s) RETURNING id",
            (mrn, f"Patient{i}", dob, phone),
        ).fetchone()[0]
        patients.append((p, mrn, phone, dob))
    return World(pid, specialty, slots, patients)


@pytest.fixture
def api(settings, test_db, fd_templates) -> Iterator[TestClient]:
    identity_web.reset_for_tests()
    with TestClient(create_app(settings, db_name=test_db)) as c:
        # Unit tests never call a model: no guard B unless a test installs a fake (ADR 0022).
        c.app.state.staff_guard_provider = None
        yield c


def outbox_for(su: psycopg.Connection, phone: str) -> list[tuple[str, str]]:
    return su.execute(
        "SELECT template_key, rendered_text FROM sms_mock_outbox WHERE to_number = %s ORDER BY id",
        (phone,),
    ).fetchall()


def otp_for(su: psycopg.Connection, phone: str) -> str:
    import re

    text = [t for k, t in outbox_for(su, phone) if k == "identity.otp_code"][-1]
    return re.search(r"\b(\d{6})\b", text).group(1)
