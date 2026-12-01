"""Deterministic synthetic population generator (ADR 0011). Synthetic data only (rule 6).

Same (size, seed, as_of) -> byte-identical CSV files. Every table is written as a COPY-ready
CSV (header + rows); state transitions (approvals, scheduling, issuing) are written to separate
step files and applied by the loader through clinic.seed_transition (never by bypassing the
database's constraints).

Fake identifiers (documented in datasets/synthetic/README.md, enforced by CHECK constraints):
  MRN   SYN-NNNNNNN
  phone +9200NNNNNNNN  (not a dialable Pakistani number: no number starts with 0 after +92)
  CNIC  0NNNN-NNNNNNN-N (real CNICs start with a province code 1-7)
"""

from __future__ import annotations

import csv
import hashlib
import json
import random
import uuid
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from itertools import accumulate
from pathlib import Path

from datasets.synthetic.generator import clinical as C
from datasets.synthetic.generator import names as N

PKT = timezone(timedelta(hours=5))
REPO = Path(__file__).resolve().parents[3]
FORMULARY_CSV = REPO / "datasets" / "formulary" / "formulary.csv"
DEFAULT_SEED = 20261201
DEFAULT_AS_OF = date(2026, 12, 1)

# A well-formed argon2id string that is the hash of no known password: synthetic staff accounts
# exist for referential integrity (approvers, prescribers) and cannot log in.
NO_LOGIN_HASH = "$argon2id$v=19$m=65536,t=3,p=4$c3ludGhldGljLW5vLWxvZ2lu$" + "A" * 43


@dataclass(frozen=True)
class Size:
    patients: int
    encounters: int
    providers: int
    front_desk: int
    nurses: int


SIZES: dict[str, Size] = {
    "small": Size(1_000, 10_000, 12, 3, 4),
    "full": Size(50_000, 500_000, 120, 20, 40),
}

COLUMNS: dict[str, tuple[str, ...]] = {
    "users": ("id", "username", "password_hash", "role", "display_name", "is_active"),
    "providers": ("id", "display_name", "display_name_ur", "specialty", "user_id", "active"),
    "schedules": (
        "id",
        "provider_id",
        "weekday",
        "start_time",
        "end_time",
        "slot_minutes",
        "valid_from",
        "valid_to",
    ),
    "slots": ("id", "provider_id", "schedule_id", "starts_at", "ends_at", "status"),
    "patients": (
        "id",
        "mrn",
        "synthetic",
        "given_name",
        "family_name",
        "given_name_ur",
        "family_name_ur",
        "date_of_birth",
        "sex",
        "phone",
        "cnic",
        "city",
        "area",
        "preferred_language",
        "created_at",
    ),
    "appointments": (
        "id",
        "patient_id",
        "slot_id",
        "provider_id",
        "status",
        "reason_code",
        "booked_via",
        "created_at",
        "cancelled_at",
    ),
    "waitlist": (
        "id",
        "patient_id",
        "provider_id",
        "earliest",
        "latest",
        "status",
        "offered_slot_id",
        "offer_expires_at",
        "created_at",
    ),
    "encounters": (
        "id",
        "patient_id",
        "appointment_id",
        "provider_id",
        "status",
        "started_at",
        "ended_at",
        "encounter_type",
        "complaint_code",
        "chief_complaint",
    ),
    "notes": ("id", "patient_id", "encounter_id", "created_at"),
    "note_versions": (
        "id",
        "note_id",
        "patient_id",
        "version",
        "body",
        "origin",
        "created_by",
        "created_at",
    ),
    "vitals": (
        "id",
        "encounter_id",
        "patient_id",
        "recorded_by",
        "recorded_at",
        "systolic",
        "diastolic",
        "heart_rate",
        "resp_rate",
        "temp_c",
        "spo2",
        "weight_kg",
        "height_cm",
    ),
    "medications": (
        "id",
        "patient_id",
        "encounter_id",
        "formulary_id",
        "strength",
        "dose_units",
        "frequency",
        "duration_days",
        "prescribed_by",
        "prescribed_at",
        "status",
    ),
    "orders": (
        "id",
        "patient_id",
        "encounter_id",
        "ordered_by",
        "code",
        "display",
        "status",
        "ordered_at",
        "resulted_at",
    ),
    "results": (
        "id",
        "order_id",
        "patient_id",
        "code",
        "display",
        "value_numeric",
        "unit",
        "reference_range",
        "ref_low",
        "ref_high",
        "abnormal_flag",
        "observed_at",
        "origin",
        "created_at",
    ),
    "referrals": (
        "id",
        "patient_id",
        "encounter_id",
        "specialty",
        "to_provider",
        "reason",
        "letter_body",
        "origin",
        "created_by",
        "created_at",
    ),
    "follow_ups": (
        "id",
        "patient_id",
        "encounter_id",
        "note_version_id",
        "kind",
        "due_date",
        "instructions",
        "origin",
        "created_by",
        "created_at",
    ),
}
LOAD_ORDER: tuple[str, ...] = tuple(COLUMNS)

# Applied in this order by the loader (each via clinic.seed_transition).
STEPS: tuple[tuple[str, str], ...] = (
    ("note_version", "approved"),
    ("result", "approved"),
    ("referral", "approved"),
    ("referral", "issued"),
    ("follow_up", "approved"),
    ("follow_up", "scheduled"),
    ("follow_up", "completed"),
)


def step_file(artifact: str, state: str) -> str:
    return f"step_{artifact}_{state}.csv"


def load_formulary(path: Path = FORMULARY_CSV) -> dict[str, tuple[str, tuple[str, ...]]]:
    """generic name -> (formulary id, strengths)."""
    out: dict[str, tuple[str, tuple[str, ...]]] = {}
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            out[row["generic_name"]] = (row["id"], tuple(row["strengths"].split(";")))
    return out


class _Writers:
    def __init__(self, out: Path) -> None:
        out.mkdir(parents=True, exist_ok=True)
        self.out = out
        self.files: dict[str, object] = {}
        self.writers: dict[str, csv.writer] = {}
        self.counts: dict[str, int] = {}
        for table, cols in COLUMNS.items():
            self._open(f"{table}.csv", table, cols)
        for art, state in STEPS:
            self._open(step_file(art, state), f"{art}:{state}", ("id", "actor", "at"))

    def _open(self, filename: str, key: str, header: tuple[str, ...]) -> None:
        fh = (self.out / filename).open("w", encoding="utf-8", newline="")
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        self.files[key], self.writers[key], self.counts[key] = fh, w, 0

    def row(self, key: str, values: tuple) -> None:
        self.writers[key].writerow(values)
        self.counts[key] += 1

    def close(self) -> None:
        for fh in self.files.values():
            fh.close()


def _ts(dt: datetime | None) -> str | None:
    return None if dt is None else dt.isoformat()


@dataclass
class _Patient:
    id: str
    sex: str
    age: int
    profiles: tuple[str, ...]
    hba1c: float
    weight: float
    height: float
    home: int


class Generator:
    def __init__(
        self, size: str = "small", seed: int = DEFAULT_SEED, as_of: date = DEFAULT_AS_OF
    ) -> None:
        self.size_name = size
        self.size = SIZES[size]
        self.seed = seed
        self.as_of = as_of
        self.as_of_dt = datetime.combine(as_of, time(0, 0), PKT)
        self.formulary = load_formulary()

    # Deterministic UUIDs: a keyed hash of (seed, kind, index).
    def uid(self, kind: str, i: int) -> str:
        digest = hashlib.blake2b(f"{self.seed}:{kind}:{i}".encode(), digest_size=16).digest()
        return str(uuid.UUID(bytes=digest, version=4))

    def rng(self, stream: str) -> random.Random:
        return random.Random(f"{self.seed}:{stream}")  # noqa: S311 - synthetic data, not crypto

    # ------------------------------------------------------------------ staff and providers
    def _staff(self, w: _Writers) -> None:
        r = self.rng("staff")
        s = self.size
        self.provider_user: list[str] = []
        self.provider_ids: list[str] = []
        self.provider_specialty: list[str] = []
        specialties = [sp for sp, _ in N.SPECIALTIES]
        sp_weights = [wt for _, wt in N.SPECIALTIES]
        for p in range(s.providers):
            given, given_ur = r.choice(N.MALE_GIVEN if r.random() < 0.55 else N.FEMALE_GIVEN)
            fam, fam_ur = r.choice(N.FAMILY)
            user_id, prov_id = self.uid("user.clinician", p), self.uid("provider", p)
            specialty = "general_practice" if p < 2 else r.choices(specialties, sp_weights)[0]
            w.row(
                "users",
                (
                    user_id,
                    f"syn.dr{p + 1:04d}",
                    NO_LOGIN_HASH,
                    "clinician",
                    f"Dr {given} {fam}",
                    "t",
                ),
            )
            w.row(
                "providers",
                (
                    prov_id,
                    f"Dr {given} {fam}",
                    f"ڈاکٹر {given_ur} {fam_ur}",
                    specialty,
                    user_id,
                    "t",
                ),
            )
            self.provider_user.append(user_id)
            self.provider_ids.append(prov_id)
            self.provider_specialty.append(specialty)
        self.nurse_users = []
        for role, count, prefix in (("front_desk", s.front_desk, "fd"), ("nurse", s.nurses, "rn")):
            for i in range(count):
                given, _ = r.choice(N.FEMALE_GIVEN if r.random() < 0.7 else N.MALE_GIVEN)
                fam, _ = r.choice(N.FAMILY)
                uid = self.uid(f"user.{role}", i)
                w.row(
                    "users",
                    (uid, f"syn.{prefix}{i + 1:04d}", NO_LOGIN_HASH, role, f"{given} {fam}", "t"),
                )
                if role == "nurse":
                    self.nurse_users.append(uid)
        self.gp_like = [
            i
            for i, sp in enumerate(self.provider_specialty)
            if sp in ("general_practice", "internal_medicine", "paediatrics")
        ]

    # ------------------------------------------------------------------ schedules and slots
    def _schedules(self, w: _Writers) -> list[tuple[str, int, datetime]]:
        r = self.rng("schedules")
        start = self.as_of - timedelta(days=28)
        end = self.as_of + timedelta(days=27)
        slots: list[tuple[str, int, datetime]] = []
        n_slot = 0
        for p, prov_id in enumerate(self.provider_ids):
            days = sorted(r.sample(range(6), r.choice((5, 6))))  # 0 = Monday ... 5 = Saturday
            begin = time(9, 0) if r.random() < 0.6 else time(17, 0)
            finish = time(begin.hour + 4, 0)
            sched_ids = {}
            for wd in days:
                sid = self.uid("schedule", p * 7 + wd)
                sched_ids[wd] = sid
                w.row(
                    "schedules",
                    (
                        sid,
                        prov_id,
                        wd,
                        begin.isoformat(),
                        finish.isoformat(),
                        15,
                        start.isoformat(),
                        end.isoformat(),
                    ),
                )
            for d in range(56):
                day = start + timedelta(days=d)
                if day.weekday() not in sched_ids:
                    continue
                first = datetime.combine(day, begin, PKT)
                for k in range(16):
                    slots.append((sched_ids[day.weekday()], p, first + timedelta(minutes=15 * k)))
                    n_slot += 1
        return slots

    # ------------------------------------------------------------------ patients
    def _patients(self, w: _Writers) -> None:
        r = self.rng("patients")
        places = [(c, areas) for c, _, areas in N.PLACES]
        place_w = list(accumulate(wt for _, wt, _ in N.PLACES))
        self.patients: list[_Patient] = []
        weights: list[float] = []
        for i in range(self.size.patients):
            sex = "female" if r.random() < 0.52 else "male"
            given, given_ur = r.choice(N.FEMALE_GIVEN if sex == "female" else N.MALE_GIVEN)
            fam, fam_ur = r.choice(N.FAMILY)
            age = int(min(90, max(0, r.gauss(36, 20))))
            dob = self.as_of - timedelta(days=age * 365 + r.randrange(365))
            city, areas = places[bisect_right(place_w, r.random() * place_w[-1])]
            area = r.choice(areas)
            x = (i * 7_654_321 + 1_234_567) % 10**12
            digits = f"{x:012d}"
            cnic = f"0{digits[:4]}-{digits[4:11]}-{digits[11]}"
            phone = f"+9200{r.randrange(10**8):08d}"
            lang = "ur" if r.random() < 0.6 else "en"
            created = self.as_of_dt - timedelta(days=r.randrange(5 * 365), minutes=r.randrange(600))
            profiles = tuple(
                name
                for name, prev in C.PROFILES
                if age >= 18 and r.random() < prev * (1.6 if age >= 50 else 0.7)
            )
            pid = self.uid("patient", i)
            w.row(
                "patients",
                (
                    pid,
                    f"SYN-{i + 1:07d}",
                    "t",
                    given,
                    fam,
                    given_ur,
                    fam_ur,
                    dob.isoformat(),
                    sex,
                    phone,
                    cnic,
                    city,
                    area,
                    lang,
                    _ts(created),
                ),
            )
            height = (
                (r.gauss(163, 8) if sex == "female" else r.gauss(172, 8))
                if age >= 16
                else 75 + age * 5.5
            )
            weight = max(
                8.0,
                (r.gauss(66, 13) if age >= 16 else 9 + age * 3)
                + (8 if "diabetes" in profiles else 0),
            )
            self.patients.append(
                _Patient(
                    pid,
                    sex,
                    age,
                    profiles,
                    r.gauss(7.6, 1.0),
                    round(weight, 1),
                    round(min(205, height), 1),
                    r.choice(self.gp_like or [0]),
                )
            )
            weights.append(1.0 + 2.5 * len(profiles) + r.expovariate(1.0))
        self.patient_cum = list(accumulate(weights))

    def _draw_patients(self, r: random.Random, k: int) -> list[int]:
        return r.choices(range(len(self.patients)), cum_weights=self.patient_cum, k=k)

    # ------------------------------------------------------------------ appointments
    def _appointments(self, w: _Writers, slots: list[tuple[str, int, datetime]]):
        r = self.rng("appointments")
        drawn = self._draw_patients(r, len(slots))
        completed: list[tuple[int, int, datetime, str]] = []
        future_open: list[str] = []
        vias = ("web", "phone", "front_desk", "chat", "voice")
        via_w = (30, 35, 25, 7, 3)
        for n, ((sched_id, p, starts), pat) in enumerate(zip(slots, drawn, strict=True)):
            slot_id = self.uid("slot", n)
            past = starts < self.as_of_dt
            status = None
            if r.random() < (0.82 if past else 0.55):
                if past:
                    status = r.choices(("completed", "no_show", "cancelled"), (85, 7, 8))[0]
                else:
                    status = r.choices(("booked", "cancelled"), (93, 7))[0]
            blocked = status is None and not past and r.random() < 0.03
            slot_status = (
                "booked"
                if status in ("booked", "completed", "no_show")
                else "blocked"
                if blocked
                else "open"
            )
            w.row(
                "slots",
                (
                    slot_id,
                    self.provider_ids[p],
                    sched_id,
                    _ts(starts),
                    _ts(starts + timedelta(minutes=15)),
                    slot_status,
                ),
            )
            if slot_status == "open" and not past:
                future_open.append(slot_id)
            if status is None:
                continue
            appt_id = self.uid("appointment", n)
            created = starts - timedelta(days=r.randint(1, 14), minutes=r.randrange(600))
            cancelled = (
                (created + (starts - created) * r.random()) if status == "cancelled" else None
            )
            reason = r.choice(("consultation", "review", "follow_up", "new_problem"))
            w.row(
                "appointments",
                (
                    appt_id,
                    self.patients[pat].id,
                    slot_id,
                    self.provider_ids[p],
                    status,
                    reason,
                    r.choices(vias, via_w)[0],
                    _ts(created),
                    _ts(cancelled),
                ),
            )
            if status == "completed":
                completed.append((pat, p, starts, appt_id))
        return completed, future_open

    # ------------------------------------------------------------------ encounters + clinical
    def _encounter_plan(self, completed) -> list[tuple]:
        r = self.rng("encounters")
        n_total = self.size.encounters
        completed = completed[:n_total]
        plan = [
            (starts + timedelta(minutes=r.randint(0, 10)), pat, p, appt, "clinic")
            for pat, p, starts, appt in completed
        ]
        hist = n_total - len(plan)
        pats = self._draw_patients(r, hist)
        span = 3 * 365 - 29
        types = ("clinic", "walk_in", "telephone")
        for pat in pats:
            day = self.as_of - timedelta(days=29 + r.randrange(span))
            start = datetime.combine(day, time(9, 0), PKT) + timedelta(minutes=r.randrange(720))
            p = self.patients[pat].home if r.random() < 0.7 else r.randrange(len(self.provider_ids))
            plan.append((start, pat, p, None, r.choices(types, (85, 10, 5))[0]))
        plan.sort(key=lambda e: (e[0], e[1]))
        return plan

    def _clinical(self, w: _Writers, plan: list[tuple]) -> None:
        r = self.rng("clinical")
        acute_w = list(accumulate(c.weight for c in C.ACUTE))
        chronic_by_profile = {c.chronic: c for c in C.CHRONIC}
        recent = self.as_of_dt - timedelta(days=2)
        n_order = n_result = n_ref = n_fu = n_med = 0

        def capped(dt: datetime) -> datetime:
            return min(dt, self.as_of_dt - timedelta(minutes=1))

        for i, (start, pat_i, p, appt, etype) in enumerate(plan):
            pat = self.patients[pat_i]
            clinician = self.provider_user[p]
            if pat.profiles and r.random() < 0.55:
                cx = chronic_by_profile[r.choice(pat.profiles)]
            else:
                cx = C.ACUTE[bisect_right(acute_w, r.random() * acute_w[-1])]
            ended = start + timedelta(minutes=r.randint(8, 25))
            enc_id = self.uid("encounter", i)
            cc = r.choice(cx.texts)
            w.row(
                "encounters",
                (
                    enc_id,
                    pat.id,
                    appt,
                    self.provider_ids[p],
                    "closed",
                    _ts(start),
                    _ts(ended),
                    etype,
                    cx.code,
                    cc,
                ),
            )

            # Vitals
            vit = None
            if etype != "telephone" and r.random() < 0.95:
                htn = "hypertension" in pat.profiles
                sbp = int(min(220, max(85, r.gauss(142 if htn else 120, 14))))
                dbp = int(min(130, max(50, r.gauss(90 if htn else 78, 9))))
                hr = int(min(140, max(48, r.gauss(80, 11))))
                temp = round(
                    min(40.5, max(35.5, r.gauss(38.3 if cx.code == "fever" else 36.9, 0.4))), 1
                )
                spo2 = int(min(100, max(88, r.gauss(97.5, 1.2))))
                rr = int(min(30, max(12, r.gauss(16, 2))))
                vit = (sbp, dbp, hr, temp, spo2)
                w.row(
                    "vitals",
                    (
                        self.uid("vitals", i),
                        enc_id,
                        pat.id,
                        r.choice(self.nurse_users) if self.nurse_users else None,
                        _ts(start + timedelta(minutes=2)),
                        sbp,
                        dbp,
                        hr,
                        rr,
                        temp,
                        spo2,
                        round(pat.weight + r.gauss(0, 1.2), 1),
                        pat.height,
                    ),
                )

            # Medications
            rx_lines = []
            if cx.meds:
                k = r.randint(1 if cx.chronic else 0, min(cx.max_meds, len(cx.meds)))
                for j, (generic, freq, days) in enumerate(r.sample(cx.meds, k)):
                    fid, strengths = self.formulary[generic]
                    strength = r.choice(strengths)
                    duration = days or r.choice((30, 60, 90))
                    status = (
                        "completed"
                        if start + timedelta(days=duration) < self.as_of_dt
                        else "active"
                    )
                    w.row(
                        "medications",
                        (
                            self.uid("medication", i * 8 + j),
                            pat.id,
                            enc_id,
                            fid,
                            strength,
                            1,
                            freq,
                            duration,
                            clinician,
                            _ts(ended),
                            status,
                        ),
                    )
                    rx_lines.append(f"{generic} {strength} {freq}")
                    n_med += 1

            # Note (version 1), approved by the treating clinician unless recent and pending
            note_id, nv_id = self.uid("note", i), self.uid("note_version", i)
            obs = (
                f"BP {vit[0]}/{vit[1]}, HR {vit[2]}, T {vit[3]} C, SpO2 {vit[4]}%"
                if vit
                else "Telephone consultation, no observations"
            )
            body = (
                f"S: {cc}. O: {obs}. A: {cx.assessment} P: {cx.plan}"
                + (f" Rx: {'; '.join(rx_lines)}." if rx_lines else "")
                + " [synthetic record]"
            )
            w.row("notes", (note_id, pat.id, enc_id, _ts(ended)))
            w.row(
                "note_versions", (nv_id, note_id, pat.id, 1, body, "staff", clinician, _ts(ended))
            )
            if not (ended >= recent and r.random() < 0.3):
                w.row(
                    "note_version:approved",
                    (nv_id, clinician, _ts(capped(ended + timedelta(minutes=r.randint(5, 120))))),
                )

            # Labs
            for panel_code, prob in cx.labs:
                if r.random() >= prob:
                    continue
                panel = C.PANELS[panel_code]
                order_id = self.uid("order", n_order)
                n_order += 1
                ordered = start + timedelta(minutes=5)
                observed = ordered + timedelta(hours=r.randint(20, 52))
                if observed >= self.as_of_dt:  # pending: ordered, no result yet
                    w.row(
                        "orders",
                        (
                            order_id,
                            pat.id,
                            enc_id,
                            clinician,
                            panel.code,
                            panel.display,
                            "ordered",
                            _ts(ordered),
                            None,
                        ),
                    )
                    continue
                w.row(
                    "orders",
                    (
                        order_id,
                        pat.id,
                        enc_id,
                        clinician,
                        panel.code,
                        panel.display,
                        "resulted",
                        _ts(ordered),
                        _ts(observed),
                    ),
                )
                review_pending = observed >= self.as_of_dt - timedelta(days=3) and r.random() < 0.5
                for a in panel.analytes:
                    value = self._value(r, a, pat)
                    flag = self._flag(a, value)
                    rng_text = (
                        f"{'' if a.low is None else a.low}-"
                        f"{'' if a.high is None else a.high} {a.unit}"
                    )
                    res_id = self.uid("result", n_result)
                    n_result += 1
                    w.row(
                        "results",
                        (
                            res_id,
                            order_id,
                            pat.id,
                            a.code,
                            a.display,
                            value,
                            a.unit,
                            rng_text,
                            a.low,
                            a.high,
                            flag,
                            _ts(observed),
                            "system",
                            _ts(observed),
                        ),
                    )
                    if not review_pending:
                        w.row(
                            "result:approved",
                            (
                                res_id,
                                clinician,
                                _ts(capped(observed + timedelta(hours=r.randint(1, 30)))),
                            ),
                        )

            # Referral
            if cx.referral and r.random() < cx.referral[1]:
                specialty = cx.referral[0]
                ref_id = self.uid("referral", n_ref)
                n_ref += 1
                reason = C.REFERRAL_REASONS[specialty]
                w.row(
                    "referrals",
                    (
                        ref_id,
                        pat.id,
                        enc_id,
                        specialty,
                        None,
                        reason,
                        f"Dear colleague, please see this patient. {reason} "
                        f"Summary: {cx.assessment} [synthetic record]",
                        "staff",
                        clinician,
                        _ts(ended),
                    ),
                )
                if not (ended >= recent and r.random() < 0.4):
                    appr = capped(ended + timedelta(minutes=30))
                    w.row("referral:approved", (ref_id, clinician, _ts(appr)))
                    w.row(
                        "referral:issued",
                        (ref_id, clinician, _ts(capped(appr + timedelta(hours=20)))),
                    )

            # Follow-up
            kind, prob, days = cx.follow_up
            if r.random() < prob:
                fu_id = self.uid("follow_up", n_fu)
                n_fu += 1
                due = start.date() + timedelta(days=r.choice(days))
                w.row(
                    "follow_ups",
                    (
                        fu_id,
                        pat.id,
                        enc_id,
                        nv_id,
                        kind,
                        due.isoformat(),
                        f"{kind.capitalize()} after: {cx.assessment}",
                        "staff",
                        clinician,
                        _ts(ended),
                    ),
                )
                if ended >= recent and r.random() < 0.3:
                    continue  # still a draft awaiting the clinician
                appr = capped(ended + timedelta(minutes=r.randint(5, 90)))
                w.row("follow_up:approved", (fu_id, clinician, _ts(appr)))
                w.row("follow_up:scheduled", (fu_id, clinician, _ts(appr + timedelta(seconds=1))))
                overdue_window = due < self.as_of and due >= self.as_of - timedelta(days=14)
                done_p = 0.4 if overdue_window else 0.9
                if due < self.as_of and r.random() < done_p:
                    done = datetime.combine(due, time(12, 0), PKT)
                    w.row("follow_up:completed", (fu_id, clinician, _ts(capped(done))))

    @staticmethod
    def _value(r: random.Random, a: C.Analyte, pat: _Patient) -> float:
        diabetic = "diabetes" in pat.profiles
        if a.code == "hba1c":
            v = r.gauss(pat.hba1c, 0.45) if diabetic else r.gauss(5.3, 0.35)
        elif a.code == "fbg":
            v = r.gauss(pat.hba1c * 22, 25) if diabetic else r.gauss(92, 10)
        elif a.code == "tsh" and "hypothyroidism" in pat.profiles:
            v = abs(r.gauss(3.8, 2.6))
        else:
            v = r.gauss(a.mean, a.sd)
        return round(max(v, 0.01), a.decimals)

    @staticmethod
    def _flag(a: C.Analyte, v: float) -> str:
        lo_c, hi_c = a.critical
        if (lo_c is not None and v <= lo_c) or (hi_c is not None and v >= hi_c):
            return "critical"
        if a.low is not None and v < a.low:
            return "low"
        if a.high is not None and v > a.high:
            return "high"
        return "normal"

    # ------------------------------------------------------------------ waitlist
    def _waitlist(self, w: _Writers, future_open: list[str]) -> None:
        r = self.rng("waitlist")
        n = max(5, self.size.patients * 15 // 1000)
        for i, pat_i in enumerate(r.sample(range(len(self.patients)), n)):
            earliest = self.as_of + timedelta(days=r.randint(0, 7))
            latest = earliest + timedelta(days=r.randint(7, 28))
            status = r.choices(
                ("waiting", "offered", "expired", "accepted", "cancelled"), (75, 10, 8, 4, 3)
            )[0]
            offered = expires = None
            if status == "offered" and future_open:
                offered = r.choice(future_open)
                expires = self.as_of_dt + timedelta(hours=r.randint(2, 24))
            elif status == "offered":
                status = "waiting"
            prov = (
                self.provider_ids[r.randrange(len(self.provider_ids))] if r.random() < 0.5 else None
            )
            created = self.as_of_dt - timedelta(days=r.randint(1, 30))
            w.row(
                "waitlist",
                (
                    self.uid("waitlist", i),
                    self.patients[pat_i].id,
                    prov,
                    earliest.isoformat(),
                    latest.isoformat(),
                    status,
                    offered,
                    _ts(expires),
                    _ts(created),
                ),
            )

    # ------------------------------------------------------------------ run
    def run(self, out: Path) -> dict:
        w = _Writers(out)
        try:
            self._staff(w)
            slots = self._schedules(w)
            self._patients(w)
            completed, future_open = self._appointments(w, slots)
            plan = self._encounter_plan(completed)
            self._clinical(w, plan)
            self._waitlist(w, future_open)
        finally:
            w.close()
        manifest = {
            "generator": "datasets.synthetic.generator",
            "size": self.size_name,
            "seed": self.seed,
            "as_of": self.as_of.isoformat(),
            "synthetic": True,
            "counts": w.counts,
            "sha256": {
                f.name: hashlib.sha256(f.read_bytes()).hexdigest()
                for f in sorted(out.glob("*.csv"))
            },
        }
        (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        return manifest
