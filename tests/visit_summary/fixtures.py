"""Fixtures for the after-visit summary (ADR 0034): a closed synthetic visit with an approved
note, a test order, an approved referral and follow-up and a next appointment; a fake drafting
model and a fake guard B. No model is ever called."""

from __future__ import annotations

import datetime as dt
import json
import os
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg
import pytest

from services.frontdesk.scheduling import Actor, Scheduler
from services.safety.outbound_guard import OutboundVerdict
from services.safety.pg import seed_catalog
from services.safety.templates.registry import TemplateError, load_catalog
from tests.frontdesk.fixtures import otp_for

AVS_KEYS = ("avs.safety_net", "avs.ready_sms")
NOTE = (
    "S: Cough for two weeks. O: BP 128/82, HR 80. A: Viral bronchitis, settling. "
    "P: Full blood count and chest X-ray today; review in clinic in two weeks with the "
    "reports; bring previous X-ray films. Rx: amoxicillin 500 mg three times a day. "
    "[synthetic record]"
)


@pytest.fixture(scope="session")
def avs_templates(settings, test_db, fd_templates) -> None:  # noqa: ANN001
    """Seed-profile approval of the two AVS templates in the TEST database (never production)."""
    with psycopg.connect(
        **settings.conn_kwargs("superuser", test_db),
        autocommit=True,
        options="-c search_path=clinic",
    ) as su:
        approver = su.execute(
            "INSERT INTO users (username, password_hash, role, display_name) VALUES "
            "(%s, '$argon2id$v=19$m=65536,t=3,p=4$x$y', 'clinician', 'AVS approver') RETURNING id",
            (f"avsapprover-{os.getpid()}",),
        ).fetchone()[0]
        cat = load_catalog()
        for key in AVS_KEYS:
            try:
                seed_catalog(su, approver, {key: cat[key]}, deploy_profile="test")
            except TemplateError:
                pass


@dataclass
class FakeResult:
    text: str
    record: Any = None


@dataclass
class FakeDrafter:
    """A chat client returning a fixed JSON answer; records the calls."""

    steps: list[dict] = field(default_factory=list)
    raw: str | None = None
    fail: bool = False
    calls: list[list[dict]] = field(default_factory=list)

    def chat(self, messages, **kw):  # noqa: ANN001, ANN003, ANN201
        self.calls.append(messages)
        if self.fail:
            raise RuntimeError("endpoint down")
        rec = type("R", (), {"call_id": "fake-call-1"})()
        return FakeResult(
            self.raw if self.raw is not None else json.dumps({"steps": self.steps}), rec
        )


@dataclass
class FakeGuard:
    label: str = "safe"
    seen: list[str] = field(default_factory=list)

    def verdict(self, text: str) -> OutboundVerdict:
        self.seen.append(text)
        return OutboundVerdict(self.label, "ok", "guard-call-1")


GOOD_STEPS = [
    {
        "en": "Go to the clinic laboratory for the tests that were ordered.",
        "ur": "جو ٹیسٹ لکھے گئے ہیں ان کے لیے کلینک کی لیبارٹری جائیں۔",
        "source": "F1",
    },
    {
        "en": "Bring your previous X-ray films to the next visit.",
        "ur": "اگلی ملاقات پر اپنی پچھلی ایکسرے فلمیں ساتھ لائیں۔",
        "source": "bring previous X-ray films",
    },
]


@dataclass(frozen=True)
class Visit:
    encounter_id: uuid.UUID
    patient: tuple  # (id, mrn, phone, dob) as in tests.frontdesk.fixtures.World
    clinician_token: str
    clinician_id: uuid.UUID


@pytest.fixture
def visit(su, app_conn, factory, world, avs_templates) -> Visit:  # noqa: ANN001
    """A closed visit 1 day ago for world.patients[0], with an approved note, one ordered test,
    an approved referral, an approved follow-up and the next booked appointment."""
    pat = world.patients[0]
    clin = factory.user("clinician")
    su.execute("UPDATE users SET display_name = 'Dr Avs Clinician' WHERE id = %s", (clin.id,))
    start = dt.datetime.now(dt.UTC) - dt.timedelta(days=1)
    enc = su.execute(
        "INSERT INTO encounters (patient_id, provider_id, status, started_at, ended_at) "
        "VALUES (%s, %s, 'closed', %s, %s) RETURNING id",
        (pat[0], world.provider_id, start, start + dt.timedelta(minutes=20)),
    ).fetchone()[0]
    note = su.execute(
        "INSERT INTO notes (patient_id, encounter_id) VALUES (%s, %s) RETURNING id", (pat[0], enc)
    ).fetchone()[0]
    nv = su.execute(
        "INSERT INTO note_versions (note_id, patient_id, version, body, origin, created_by) "
        "VALUES (%s, %s, 1, %s, 'staff', %s) RETURNING id",
        (note, pat[0], NOTE, clin.id),
    ).fetchone()[0]
    su.execute(
        "INSERT INTO orders (patient_id, encounter_id, ordered_by, code, display) "
        "VALUES (%s, %s, %s, 'cbc', 'Complete blood count')",
        (pat[0], enc, clin.id),
    )
    ref = su.execute(
        "INSERT INTO referrals (patient_id, encounter_id, specialty, reason, letter_body, origin, "
        "created_by) VALUES (%s, %s, 'cardiology', 'SENTINEL-REASON exertional angina', "
        "'SENTINEL-LETTER', 'staff', %s) RETURNING id",
        (pat[0], enc, clin.id),
    ).fetchone()[0]
    fu = su.execute(
        "INSERT INTO follow_ups (patient_id, encounter_id, note_version_id, kind, due_date, "
        "instructions, origin, created_by) VALUES (%s, %s, %s, 'review', %s, "
        "'SENTINEL-INSTRUCTIONS bronchitis', 'staff', %s) RETURNING id",
        (pat[0], enc, nv, dt.date.today() + dt.timedelta(days=14), clin.id),
    ).fetchone()[0]
    for art, rid in (("note_version", nv), ("referral", ref), ("follow_up", fu)):
        su.execute("SELECT clinic_transition(%s, %s, 'approved', %s)", (art, rid, clin.token))
    # the next booked appointment: the world's first future slot, booked through the scheduler
    # (marks the slot taken, so other tests' free-slot searches never offer it)
    Scheduler(app_conn).book(
        pat[0], world.slots[0], via="front_desk", actor=Actor("system", "test")
    )
    return Visit(enc, pat, clin.token, clin.id)


def verify(api, su, patient) -> str:  # noqa: ANN001
    _pid, mrn, phone, dob = patient
    r = api.post("/patient/verify/start", json={"mrn": mrn, "dob": dob.isoformat()})
    vid = r.json()["verification_id"]
    r = api.post(
        "/patient/verify/confirm", json={"verification_id": vid, "code": otp_for(su, phone)}
    )
    assert r.json()["status"] == "verified", r.text
    return r.json()["session_token"]


def install(api, drafter: FakeDrafter | None = None, guard: FakeGuard | None = None) -> None:  # noqa: ANN001
    api.app.state.avs_drafter_provider = (lambda: (drafter, "fake/30b@rev")) if drafter else None
    api.app.state.staff_guard_provider = (lambda: guard) if guard else None
