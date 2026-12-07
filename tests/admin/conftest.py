"""Admin dashboard fixtures: a dedicated, freshly migrated database with exactly known data.

Every row is synthetic. Sentinel strings (names, MRN, phone, message text, justification-free)
let the PHI tests prove that no patient detail or message content reaches an admin response.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from scripts.db.bootstrap import apply_seed_profile, migrate
from services.admin import api as admin_api
from services.api.main import create_app
from tests.conftest import Factory, template_version_values

PKT = dt.timezone(dt.timedelta(hours=5))
# Wednesday 2031-03-12 10:00 PKT. Week = Mon 2031-03-10 00:00 .. now.
NOW = dt.datetime(2031, 3, 12, 10, 0, tzinfo=PKT)
SENTINELS = {
    "given": "Zqsentinelgiven",
    "family": "Zqsentinelfamily",
    "mrn": "SYN-ZQSENTINEL-1",
    "phone": "+920000777001",
    "chat": "ZQ-SENTINEL-CHAT-TEXT chest pain synthetic",
    "dob": "1977-07-17",
}


def at(day: int, hh: int, mm: int = 0) -> dt.datetime:
    return dt.datetime(2031, 3, day, hh, mm, tzinfo=PKT)


@dataclass
class Seeded:
    users: dict[str, object] = field(default_factory=dict)
    expected: dict = field(default_factory=dict)


@pytest.fixture(scope="session")
def admin_db(settings, fresh_db) -> str:
    name = fresh_db("clinic_admin")
    migrate(settings, name)
    apply_seed_profile(settings, name)
    return name


@pytest.fixture(scope="session")
def admin_su(settings, admin_db) -> Iterator[psycopg.Connection]:
    with psycopg.connect(
        **settings.conn_kwargs("superuser", admin_db),
        autocommit=True,
        options="-c search_path=clinic",
    ) as conn:
        yield conn


def _chat(su: psycopg.Connection, created: dt.datetime, patient_id=None) -> tuple[uuid.UUID, str]:
    ref = f"chat:{uuid.uuid4().hex}"
    cid = su.execute(
        "INSERT INTO chat_conversations (ref, token_sha256, language, patient_id, created_at) "
        "VALUES (%s, %s, 'en', %s, %s) RETURNING id",
        (ref, uuid.uuid4().hex * 2, patient_id, created),
    ).fetchone()[0]
    return cid, ref


@pytest.fixture(scope="session")
def seeded(admin_su) -> Seeded:
    su = admin_su
    f = Factory(su)
    s = Seeded()
    for role in ("admin", "front_desk", "nurse", "clinician", "patient"):
        s.users[role] = f.user(role)
    fd = s.users["front_desk"]

    patient = su.execute(
        "INSERT INTO patients (mrn, given_name, family_name, date_of_birth, phone) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (SENTINELS["mrn"], SENTINELS["given"], SENTINELS["family"], SENTINELS["dob"],
         SENTINELS["phone"]),
    ).fetchone()[0]  # fmt: skip
    prov = su.execute(
        "INSERT INTO providers (display_name, specialty) VALUES ('Dr Synthetic', 'gp') RETURNING id"
    ).fetchone()[0]

    def slot(start: dt.datetime) -> uuid.UUID:
        return su.execute(
            "INSERT INTO slots (provider_id, starts_at, ends_at, status) "
            "VALUES (%s, %s, %s, 'booked') RETURNING id",
            (prov, start, start + dt.timedelta(minutes=15)),
        ).fetchone()[0]

    def appt(start: dt.datetime, status: str, cancelled_at=None) -> uuid.UUID:
        return su.execute(
            "INSERT INTO appointments (patient_id, slot_id, provider_id, status, booked_via, "
            "cancelled_at) VALUES (%s, %s, %s, %s, 'web', %s) RETURNING id",
            (patient, slot(start), prov, status, cancelled_at),
        ).fetchone()[0]

    # Today (Wed 12th): booked 09:00, completed 08:00, no-show 08:30, booked later 16:00,
    # cancelled 11:00 (cancelled today at 07:00). Monday: completed, no-show. Last week (Fri 7th):
    # booked (outside both periods). Next Monday 17th: booked (outside the week).
    appt(at(12, 9), "booked")
    appt(at(12, 8), "completed")
    appt(at(12, 8, 30), "no_show")
    appt(at(12, 16), "booked")
    appt(at(12, 11), "cancelled", at(12, 7))
    appt(at(10, 9), "completed")
    appt(at(10, 10), "no_show")
    appt(at(11, 9), "cancelled", at(10, 12))  # cancelled Monday (this week, not today)
    appt(at(7, 9), "booked")
    appt(at(17, 9), "booked")

    # Waitlist offers: today 2 offered (1 accepted today), Monday 1 declined, last week 1 accepted.
    wl = su.execute(
        "INSERT INTO waitlist (patient_id, earliest, latest) VALUES (%s, '2031-03-01', "
        "'2031-03-30') RETURNING id",
        (patient,),
    ).fetchone()[0]

    def offer(offered: dt.datetime, status: str, responded=None, appointment=None) -> None:
        su.execute(
            "INSERT INTO waitlist_offers (waitlist_id, patient_id, slot_id, status, offered_at, "
            "expires_at, responded_at, response_channel, appointment_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (wl, patient, slot(offered + dt.timedelta(days=1, hours=3)), status, offered,
             offered + dt.timedelta(hours=2), responded, None if responded is None else "web",
             appointment),
        )  # fmt: skip

    offer(at(12, 8), "accepted", at(12, 8, 20), appt(at(13, 9), "booked"))
    offer(at(12, 9), "offered")
    offer(at(10, 8), "declined", at(10, 9))
    offer(at(6, 8), "accepted", at(6, 9), appt(at(8, 9), "booked"))

    # Chats: 2 today (3 patient messages), 1 Monday (1 message), 1 last week (1 message).
    c1, ref1 = _chat(su, at(12, 8), patient)
    c2, ref2 = _chat(su, at(12, 9))
    c3, ref3 = _chat(su, at(10, 9))
    c4, _ = _chat(su, at(5, 9))
    msg_ids = []
    for cid, ts in ((c1, at(12, 8, 1)), (c1, at(12, 8, 2)), (c2, at(12, 9, 1)),
                    (c3, at(10, 9, 1)), (c4, at(5, 9, 1))):  # fmt: skip
        msg_ids.append(
            su.execute(
                "INSERT INTO chat_messages (conversation_id, role, body_text, created_at) "
                "VALUES (%s, 'patient', %s, %s) RETURNING id",
                (cid, SENTINELS["chat"], ts),
            ).fetchone()[0]
        )
    # Takeovers: today c1 at 08:05 (2 min after the emergency), Monday c3.
    for cid, ts in ((c1, at(12, 8, 5)), (c3, at(10, 9, 30))):
        su.execute(
            "INSERT INTO chat_mode_events (conversation_id, mode, actor_id, created_at) "
            "VALUES (%s, 'human', %s, %s)",
            (cid, fd.id, ts),
        )

    def esc(ts: dt.datetime, severity: str, source: str, ref: str | None) -> uuid.UUID:
        ai = source in ("classifier", "guard")
        return su.execute(
            "INSERT INTO escalations (patient_id, conversation_ref, channel, source, severity, "
            "reason_codes, raised_by_service, model_id, prompt_version, raised_at) "
            "VALUES (%s, %s, 'chat', %s, %s, ARRAY['test.reason'], 'test', %s, %s, %s) "
            "RETURNING id",
            (patient, ref, source, severity, "m" if ai else None, "p" if ai else None, ts),
        ).fetchone()[0]

    # Today: emergency 08:03 on c1 (takeover at 08:05 -> 120 s); urgent 09:02 on c2, alert action
    # 'call_patient' at 09:12 (600 s); review 09:30, no action (awaiting). Monday: review on c3
    # (takeover 09:30 after 09:10 -> 1200 s). Last week: urgent (outside).
    e1 = esc(at(12, 8, 3), "emergency", "rules", ref1)
    e2 = esc(at(12, 9, 2), "urgent", "classifier", ref2)
    esc(at(12, 9, 30), "review", "uncertainty", None)
    esc(at(10, 9, 10), "review", "guard", ref3)
    esc(at(5, 9, 10), "urgent", "rules", None)
    su.execute(
        "INSERT INTO alert_actions (escalation_id, action, actor_id, created_at) "
        "VALUES (%s, 'call_patient', %s, %s)",
        (e2, fd.id, at(12, 9, 12)),
    )
    # A takeover BEFORE an escalation never counts as its first action.
    su.execute(
        "INSERT INTO chat_mode_events (conversation_id, mode, actor_id, created_at) "
        "VALUES (%s, 'ai', %s, %s)",
        (c1, fd.id, at(12, 7, 59)),
    )
    _ = e1

    # Guard B flags: today 1 unsafe (refusal_nurse), Monday 1 controversial (reask).
    su.execute(
        "INSERT INTO chat_guard_flags (conversation_id, chat_message_id, label, health, action, "
        "created_at) VALUES (%s, %s, 'unsafe', true, 'refusal_nurse', %s), "
        "(%s, %s, 'controversial', false, 'reask', %s)",
        (c1, msg_ids[0], at(12, 8, 1), c3, msg_ids[3], at(10, 9, 1)),
    )

    # Fail-safe hand-offs (staff_alerts): timeout, queue full, unavailable, guard flag, error;
    # plus an unrelated alert kind that must not count.
    def alert(kind: str, codes: list[str], ts: dt.datetime) -> None:
        su.execute(
            "INSERT INTO staff_alerts (kind, audience, severity, reason_codes, created_at) "
            "VALUES (%s, 'front_desk', 'review', %s, %s)",
            (kind, codes, ts),
        )

    alert("ai_check_unavailable", ["classifier.timeout"], at(12, 8))
    alert("chat_ai_unavailable", ["intent.timeout"], at(12, 8, 10))
    alert("ai_check_unavailable", ["classifier.queue_full"], at(12, 8, 20))
    alert("ai_check_unavailable", ["classifier.unavailable"], at(11, 8))
    alert("inbound_blocked", ["inbound.unsafe", "inbound.ok"], at(11, 9))
    alert("chat_guard_repeat", ["inbound.repeat_flag"], at(10, 9))
    alert("chat_ai_unavailable", ["chat.turn_error"], at(10, 10))
    alert("chat_human_requested", ["chat.human_requested"], at(12, 8))  # not a fail-safe

    # Templates: two draft versions (approved/override paths are covered by their own tests).
    for _ in range(2):
        v = template_version_values()
        su.execute(
            "INSERT INTO template_versions (template_id, version, body, slot_schema, forms, "
            "channels, phi_level, origin) VALUES (%s, 1, %s, %s, %s, %s, %s, 'system')",
            (f.template(), v["body"], v["slot_schema"], v["forms"], v["channels"], v["phi_level"]),
        )
    return s


@pytest.fixture
def admin_client(settings, admin_db, seeded, tmp_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("CLINIC_ADMIN_SNAPSHOT", str(tmp_path / "snapshot.json"))
    monkeypatch.setenv("CLINIC_EVAL_RESULTS_DIR", str(tmp_path / "eval"))
    app = create_app(settings, db_name=admin_db)
    app.dependency_overrides[admin_api.clock] = lambda: NOW.astimezone(dt.UTC)
    with TestClient(app) as c:
        c.app.state.admin_http_probe = lambda url, timeout: 200
        c.app.state.admin_meminfo = lambda: {
            "mem_total_gib": 121.7, "mem_available_gib": 40.0, "swap_total_gib": 16.0,
            "swap_used_gib": 1.0,
        }  # fmt: skip
        c.app.state.admin_endpoint_pins = FakePins()
        yield c


class FakePins:
    """Stands in for the DGX-4 version-pin check: no network, no model."""

    def __init__(self, reason: str = "ok") -> None:
        self.reason = reason
        self.calls = 0

    def check(self) -> list[dict]:
        self.calls += 1
        return [
            {"name": n, "state": "available" if self.reason == "ok" else "unavailable",
             "reason": self.reason, "pin_ok": self.reason == "ok", "endpoint": f"http://x:{p}",
             "observed_served_id": None, "observed_root": None, "observed_version": None,
             "checked_at": None}
            for n, p in (("chat", 8103), ("embed", 8105), ("rerank", 8106))
        ]  # fmt: skip


def bearer(actor) -> dict[str, str]:
    return {"Authorization": f"Bearer {actor.token}"}


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
