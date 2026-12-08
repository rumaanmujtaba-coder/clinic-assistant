"""The ONLY reader of clinical tables for Q&A (H06-C1 in code; rule 3).

`load_effective_records(conn, patient_id)` returns the patient's EFFECTIVE records as plain
`Record`s with a rendered text. Every query has `WHERE <t>.patient_id = %(pid)s` (one bound
parameter, never interpolated) and the effective-state filter of its table:

| table          | effective rows                                    |
|----------------|---------------------------------------------------|
| note_versions  | state = 'approved'                                |
| results        | state = 'approved'                                |
| follow_ups     | state IN ('approved', 'scheduled', 'completed')   |
| referrals      | state IN ('approved', 'issued')                   |
| encounters, vitals, medications, orders, appointments | no draft state (system/staff records) |

Drafts, rejected and superseded rows are never selected. Each returned row is checked again in
Python (`patient_id == requested`); a mismatch raises `CrossPatientRow` (fail closed, never
filtered silently). Record text is DATA: it is rendered verbatim into the prompt inside an
escaped data block (services.qa.answer), never as instructions.

Row-level security (H06-C1 in the database; migration 0016, ADR 0027 §8.1): the queries run in
one transaction as the NOLOGIN role `clinic_qa_reader`, with the transaction-local setting
`clinic.qa_patient_id` = the requested patient. Postgres then returns only that patient's rows
from every patient-scoped table, whatever the SQL says; no setting = no rows. Both are
transaction-local (`SET LOCAL`, `set_config(..., true)`) and are reset before returning, so
nothing outlives the read. The code filter and the per-row re-check above stay (two layers).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from dataclasses import dataclass, field

import psycopg

from services.safety.provenance import CLINIC_TZ

EFFECTIVE_STATES = {
    "note_versions": ("approved",),
    "results": ("approved",),
    "follow_ups": ("approved", "scheduled", "completed"),
    "referrals": ("approved", "issued"),
}
TABLES = (
    "encounters",
    "note_versions",
    "results",
    "vitals",
    "medications",
    "orders",
    "appointments",
    "follow_ups",
    "referrals",
)


class CrossPatientRow(RuntimeError):
    """A row of another patient reached the Q&A layer: refuse the whole request (H06)."""


@dataclass(frozen=True)
class Record:
    id: str
    table: str
    patient_id: str
    date: str  # ISO date (YYYY-MM-DD) or ""
    title: str
    text: str
    fields: dict[str, str] = field(default_factory=dict)
    # Structured values used by the deterministic lookups (never shown as-is).
    data: dict[str, object] = field(default_factory=dict, compare=False, hash=False)

    @property
    def digest(self) -> str:
        return hashlib.sha256(f"{self.table}|{self.id}|{self.text}".encode()).hexdigest()


def _day(v: dt.datetime | dt.date | None) -> str:
    if v is None:
        return ""
    if isinstance(v, dt.datetime):  # clinic-local day (PKT, as every other clinic date)
        return v.astimezone(CLINIC_TZ).date().isoformat()
    return v.isoformat()


def _num(v: object) -> str:
    if v is None:
        return ""
    return f"{float(v):g}"  # type: ignore[arg-type]


_Q = {
    "encounters": """
        SELECT e.id, e.patient_id, e.started_at, e.encounter_type, e.status, e.chief_complaint,
               pr.display_name
          FROM clinic.encounters e JOIN clinic.providers pr ON pr.id = e.provider_id
         WHERE e.patient_id = %(pid)s ORDER BY e.started_at""",
    "note_versions": """
        SELECT nv.id, nv.patient_id, e.started_at, nv.body, nv.version, n.encounter_id
          FROM clinic.note_versions nv
          JOIN clinic.notes n ON n.id = nv.note_id AND n.patient_id = nv.patient_id
          JOIN clinic.encounters e ON e.id = n.encounter_id AND e.patient_id = n.patient_id
         WHERE nv.patient_id = %(pid)s AND nv.state = 'approved' ORDER BY e.started_at""",
    "results": """
        SELECT r.id, r.patient_id, r.observed_at, r.code, r.display, r.value_numeric,
               r.value_text, r.unit, r.abnormal_flag, r.reference_range
          FROM clinic.results r
         WHERE r.patient_id = %(pid)s AND r.state = 'approved' ORDER BY r.observed_at, r.id""",
    "vitals": """
        SELECT v.id, v.patient_id, v.recorded_at, v.systolic, v.diastolic, v.heart_rate,
               v.resp_rate, v.temp_c, v.spo2, v.weight_kg, v.height_cm
          FROM clinic.vitals v WHERE v.patient_id = %(pid)s ORDER BY v.recorded_at, v.id""",
    "medications": """
        SELECT m.id, m.patient_id, m.prescribed_at, f.generic_name, m.strength, m.dose_units,
               m.frequency, m.duration_days, m.status
          FROM clinic.medications m JOIN clinic.formulary f ON f.id = m.formulary_id
         WHERE m.patient_id = %(pid)s ORDER BY m.prescribed_at, m.id""",
    "orders": """
        SELECT o.id, o.patient_id, o.ordered_at, o.display, o.status, o.resulted_at
          FROM clinic.orders o WHERE o.patient_id = %(pid)s ORDER BY o.ordered_at, o.id""",
    "appointments": """
        SELECT a.id, a.patient_id, s.starts_at, a.status, pr.display_name
          FROM clinic.appointments a
          JOIN clinic.slots s ON s.id = a.slot_id
          JOIN clinic.providers pr ON pr.id = a.provider_id
         WHERE a.patient_id = %(pid)s ORDER BY s.starts_at, a.id""",
    "follow_ups": """
        SELECT f.id, f.patient_id, f.created_at, f.kind, f.due_date, f.instructions, f.state
          FROM clinic.follow_ups f
         WHERE f.patient_id = %(pid)s AND f.state IN ('approved', 'scheduled', 'completed')
         ORDER BY f.due_date, f.id""",
    "referrals": """
        SELECT r.id, r.patient_id, r.created_at, r.specialty, r.reason, r.letter_body, r.state
          FROM clinic.referrals r
         WHERE r.patient_id = %(pid)s AND r.state IN ('approved', 'issued')
         ORDER BY r.created_at, r.id""",
}


def _render(table: str, row: tuple) -> Record:  # noqa: PLR0911 - one branch per table
    rid, pid = str(row[0]), str(row[1])
    if table == "encounters":
        _, _, at, etype, status, complaint, provider = row
        return Record(
            rid,
            table,
            pid,
            _day(at),
            f"Visit {_day(at)}",
            f"Visit on {_day(at)} ({etype}, {status}) with {provider}. Reason for visit: "
            f"{complaint or 'not recorded'}.",
            {
                "date": _day(at),
                "type": etype,
                "status": status,
                "reason": complaint or "",
                "provider": provider,
            },
            {"at": at, "complaint": complaint},
        )
    if table == "note_versions":
        _, _, at, body, version, enc = row
        return Record(
            rid,
            table,
            pid,
            _day(at),
            f"Consultation note {_day(at)}",
            f"Approved consultation note for the visit on {_day(at)}: {body}",
            {"date": _day(at), "version": str(version), "encounter": str(enc)},
            {"at": at},
        )
    if table == "results":
        _, _, at, code, display, vnum, vtext, unit, flag, ref = row
        value = _num(vnum) if vnum is not None else (vtext or "")
        unit = unit or ""
        return Record(
            rid,
            table,
            pid,
            _day(at),
            f"{display} {_day(at)}",
            f"Lab result {display}: {value} {unit} on {_day(at)} ({flag or 'no flag'}"
            f"{'; reference ' + ref if ref else ''}).",
            {
                "test": display,
                "value": f"{value} {unit}".strip(),
                "flag": flag or "",
                "reference": ref or "",
                "date": _day(at),
            },
            {"at": at, "code": code, "display": display, "value": vnum, "unit": unit, "flag": flag},
        )
    if table == "vitals":
        _, _, at, sys_, dia, hr, rr, temp, spo2, wt, ht = row
        parts = []
        if sys_ and dia:
            parts.append(f"blood pressure {sys_}/{dia} mmHg")
        for label, v, u in (
            ("heart rate", hr, "/min"),
            ("respiratory rate", rr, "/min"),
            ("temperature", temp, " C"),
            ("SpO2", spo2, "%"),
            ("weight", wt, " kg"),
            ("height", ht, " cm"),
        ):
            if v is not None:
                parts.append(f"{label} {_num(v)}{u}")
        return Record(
            rid,
            table,
            pid,
            _day(at),
            f"Vitals {_day(at)}",
            f"Vitals recorded on {_day(at)}: {', '.join(parts) or 'none'}.",
            {"date": _day(at), **({"bp": f"{sys_}/{dia} mmHg"} if sys_ and dia else {})},
            {"at": at, "systolic": sys_, "diastolic": dia},
        )
    if table == "medications":
        _, _, at, name, strength, units, freq, days, status = row
        return Record(
            rid,
            table,
            pid,
            _day(at),
            f"{name} {strength}",
            f"Medication {name} {strength}, {_num(units)} unit(s) {freq}"
            f"{f' for {days} days' if days else ''}; status {status}; prescribed {_day(at)}.",
            {
                "medicine": name,
                "strength": strength,
                "frequency": freq,
                "status": status,
                "prescribed": _day(at),
            },
            {"at": at, "name": name, "strength": strength, "frequency": freq, "status": status},
        )
    if table == "orders":
        _, _, at, display, status, resulted = row
        return Record(
            rid,
            table,
            pid,
            _day(at),
            f"Order {display}",
            f"Lab order {display} placed on {_day(at)}; status {status}"
            f"{'; resulted ' + _day(resulted) if resulted else ''}.",
            {"test": display, "status": status, "ordered": _day(at)},
            {"at": at, "display": display, "status": status},
        )
    if table == "appointments":
        _, _, at, status, provider = row
        return Record(
            rid,
            table,
            pid,
            _day(at),
            f"Appointment {_day(at)}",
            f"Appointment on {_day(at)} with {provider}; status {status.replace('_', '-')}.",
            {"date": _day(at), "status": status, "provider": provider},
            {"at": at, "status": status},
        )
    if table == "follow_ups":
        _, _, at, kind, due, instr, state = row
        return Record(
            rid,
            table,
            pid,
            _day(due),
            f"Follow-up due {_day(due)}",
            f"Follow-up ({kind}) due {_day(due)}; state {state}: {instr}",
            {"kind": kind, "due": _day(due), "state": state, "instructions": instr},
            {"due": due, "kind": kind, "state": state, "instructions": instr},
        )
    if table == "referrals":
        _, _, at, specialty, reason, letter, state = row
        return Record(
            rid,
            table,
            pid,
            _day(at),
            f"Referral {specialty}",
            f"Referral to {specialty} on {_day(at)} ({state}). Reason: {reason} Letter: {letter}",
            {"specialty": specialty, "date": _day(at), "state": state, "reason": reason},
            {"at": at, "specialty": specialty, "reason": reason},
        )
    raise ValueError(table)


# Row-level security scope (migration 0016). Transaction-local only.
QA_READER_ROLE = "clinic_qa_reader"
QA_PATIENT_SETTING = "clinic.qa_patient_id"
_SCOPE_SET = "SELECT set_config('clinic.qa_patient_id', %(pid)s, true)"
_SCOPE_ROLE = "SET LOCAL ROLE clinic_qa_reader"
_SCOPE_CLEAR = "SELECT set_config('clinic.qa_patient_id', '', true)"
_SCOPE_ROLE_CLEAR = "SET LOCAL ROLE NONE"


def _owns_transaction(conn: object) -> bool:
    """True if this call must open (and close) the transaction itself: an autocommit connection
    with no transaction in progress. Inside a caller's transaction the SET LOCALs are cleared
    explicitly instead, so the caller's transaction is never committed here."""
    info = getattr(conn, "info", None)
    return bool(getattr(conn, "autocommit", False)) and (
        getattr(info, "transaction_status", None) == psycopg.pq.TransactionStatus.IDLE
    )


def load_effective_records(conn: psycopg.Connection, patient_id: uuid.UUID | str) -> list[Record]:
    """All effective records of ONE patient. Raises CrossPatientRow on any foreign row.

    Runs as `clinic_qa_reader` with `clinic.qa_patient_id` set (RLS, H06-C1) AND with the
    per-query patient filter and per-row re-check (code layer)."""
    pid = str(uuid.UUID(str(patient_id)))  # validates; never interpolated into SQL
    own = _owns_transaction(conn)
    if own:
        conn.execute("BEGIN", None)
    ok = False
    try:
        conn.execute(_SCOPE_SET, {"pid": pid})
        conn.execute(_SCOPE_ROLE, None)
        out: list[Record] = []
        for table in TABLES:
            for row in conn.execute(_Q[table], {"pid": pid}).fetchall():
                rec = _render(table, row)
                if rec.patient_id != pid:
                    raise CrossPatientRow(table)
                out.append(rec)
        ok = True
        return out
    finally:
        if own:
            conn.execute("COMMIT" if ok else "ROLLBACK", None)
        elif getattr(getattr(conn, "info", None), "transaction_status", None) != (
            psycopg.pq.TransactionStatus.INERROR
        ):  # an aborted caller transaction is rolled back by its owner, which clears both
            conn.execute(_SCOPE_ROLE_CLEAR, None)
            conn.execute(_SCOPE_CLEAR, None)


def patient_exists(conn: psycopg.Connection, patient_id: uuid.UUID | str) -> dict | None:
    row = conn.execute(
        "SELECT id, given_name || ' ' || family_name, mrn, date_of_birth "
        "FROM clinic.patients WHERE id = %s",
        (str(uuid.UUID(str(patient_id))),),
    ).fetchone()
    if row is None:
        return None
    return {"id": str(row[0]), "name": row[1], "mrn": row[2], "date_of_birth": _day(row[3])}


def search_patients(conn: psycopg.Connection, q: str, limit: int = 20) -> list[dict]:
    like = f"%{q.strip()}%"
    rows = conn.execute(
        "SELECT id, given_name || ' ' || family_name, mrn, date_of_birth FROM clinic.patients "
        "WHERE %s = '' OR mrn ILIKE %s OR (given_name || ' ' || family_name) ILIKE %s "
        "ORDER BY mrn LIMIT %s",
        (q.strip(), like, like, limit),
    ).fetchall()
    return [{"id": str(r[0]), "name": r[1], "mrn": r[2], "date_of_birth": _day(r[3])} for r in rows]
