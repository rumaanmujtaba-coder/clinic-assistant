"""Database facts for one encounter's after-visit summary (ADR 0034 §2).

Only EFFECTIVE clinical items are used (rule 3: an unapproved item never takes effect, and being
shown to a patient is an effect): the approved note version, approved / issued referrals,
approved / scheduled follow-ups. Orders contribute the test NAME only, never a result. Referral
reasons, follow-up instructions and order codes are clinical text and are never read here.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg

from services.safety.provenance import CLINIC_TZ
from services.visit_summary.order_labels import kind_of, labels_for


class FactsError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class FollowUp:
    id: uuid.UUID
    kind: str  # review | test | call | other
    due_date: dt.date


@dataclass(frozen=True)
class NextAppointment:
    id: uuid.UUID
    starts_at: dt.datetime
    provider_name: str


@dataclass(frozen=True)
class VisitFacts:
    encounter_id: uuid.UUID
    patient_id: uuid.UUID
    patient_name: str
    mrn: str
    preferred_language: str
    visit_date: dt.date  # clinic (PKT) date of the encounter start
    clinician_name: str
    note_version_id: uuid.UUID
    note_body: str
    tests: list[tuple[uuid.UUID, str]] = field(default_factory=list)  # (order id, display name)
    referrals: list[tuple[uuid.UUID, str]] = field(default_factory=list)  # (id, specialty)
    follow_ups: list[FollowUp] = field(default_factory=list)
    next_appointment: NextAppointment | None = None
    # Curated neutral kind per order, parallel to `tests` (D-1, ADR 0039 §1). The patient text
    # and the drafting model see only these, never the recorded name.
    test_kinds: list[str] = field(default_factory=list)

    def kinds(self) -> list[str]:
        if len(self.test_kinds) == len(self.tests):
            return list(self.test_kinds)
        return [kind_of(None, d) for _, d in self.tests]

    def test_labels(self, lang: str) -> list[str]:
        return labels_for(self.kinds(), lang)

    def source_links(self) -> list[str]:
        out = [f"encounter:{self.encounter_id}", f"note_version:{self.note_version_id}"]
        out += [f"order:{i}" for i, _ in self.tests]
        out += [f"referral:{i}" for i, _ in self.referrals]
        out += [f"follow_up:{f.id}" for f in self.follow_ups]
        if self.next_appointment:
            out.append(f"appointment:{self.next_appointment.id}")
        return out

    def as_json(self) -> dict[str, Any]:
        """What the review page shows and `visit_summaries.facts` stores (no note text)."""
        na = self.next_appointment
        return {
            "visit_date": self.visit_date.isoformat(),
            "clinician_name": self.clinician_name,
            "tests": [d for _, d in self.tests],  # clinician-facing only
            "test_labels": {"en": self.test_labels("en"), "ur": self.test_labels("ur")},
            "referrals": [s for _, s in self.referrals],
            "follow_ups": [
                {"kind": f.kind, "due_date": f.due_date.isoformat()} for f in self.follow_ups
            ],
            "next_appointment": (
                {"starts_at": na.starts_at.isoformat(), "provider_name": na.provider_name}
                if na
                else None
            ),
        }


def load_facts(conn: psycopg.Connection, encounter_id: uuid.UUID) -> VisitFacts:
    enc = conn.execute(
        "SELECT e.id, e.patient_id, e.status, e.started_at, e.ended_at, pr.display_name, "
        "pa.preferred_language, pa.given_name || ' ' || pa.family_name, pa.mrn "
        "FROM clinic.encounters e JOIN clinic.providers pr ON pr.id = e.provider_id "
        "JOIN clinic.patients pa ON pa.id = e.patient_id WHERE e.id = %s",
        (encounter_id,),
    ).fetchone()
    if enc is None:
        raise FactsError("not_found")
    eid, pid, status, started, ended, clinician, lang, name, mrn = enc
    if status != "closed":
        raise FactsError("encounter_open")
    note = conn.execute(
        "SELECT nv.id, nv.body FROM clinic.notes n "
        "JOIN clinic.note_versions nv ON nv.note_id = n.id "
        "WHERE n.encounter_id = %s AND nv.state = 'approved' ORDER BY nv.approved_at DESC LIMIT 1",
        (eid,),
    ).fetchone()
    if note is None:
        raise FactsError("no_approved_note")
    tests = conn.execute(
        "SELECT id, display, code FROM clinic.orders WHERE encounter_id = %s "
        "AND status <> 'cancelled' "
        "ORDER BY ordered_at, display",
        (eid,),
    ).fetchall()
    refs = conn.execute(
        "SELECT id, specialty FROM clinic.referrals WHERE encounter_id = %s "
        "AND state IN ('approved', 'issued') ORDER BY created_at",
        (eid,),
    ).fetchall()
    fus = conn.execute(
        "SELECT id, kind, due_date FROM clinic.follow_ups WHERE encounter_id = %s "
        "AND state IN ('approved', 'scheduled') ORDER BY due_date",
        (eid,),
    ).fetchall()
    after = ended or started
    nxt = conn.execute(
        "SELECT a.id, s.starts_at, pr.display_name FROM clinic.appointments a "
        "JOIN clinic.slots s ON s.id = a.slot_id JOIN clinic.providers pr ON pr.id = s.provider_id "
        "WHERE a.patient_id = %s AND a.status = 'booked' AND s.starts_at > greatest(now(), %s) "
        "ORDER BY s.starts_at LIMIT 1",
        (pid, after),
    ).fetchone()
    return VisitFacts(
        encounter_id=eid,
        patient_id=pid,
        patient_name=name,
        mrn=mrn,
        preferred_language=lang if lang in ("en", "ur") else "en",
        visit_date=started.astimezone(CLINIC_TZ).date(),
        clinician_name=clinician,
        note_version_id=note[0],
        note_body=note[1],
        tests=[(r[0], r[1]) for r in tests],
        test_kinds=[kind_of(r[2], r[1]) for r in tests],
        referrals=[(r[0], r[1]) for r in refs],
        follow_ups=[FollowUp(r[0], r[1], r[2]) for r in fus],
        next_appointment=NextAppointment(nxt[0], nxt[1], nxt[2]) if nxt else None,
    )
