"""SYNTHETIC doctors and free times for every main kind of doctor (dev only; ADR 0041 §1).

    uv run python -m scripts.db.seed_specialties [--days 14] [--dry-run] [--db NAME]

Owner-approved (2026-12-29): each main specialty gets at least 2 active doctors with free times
on each clinic day (Monday to Saturday) of the next `--days` days. New doctors are clearly
synthetic ("Dr Demo Mahnoor"); a specialty that already has 2 dev doctors gets none. Only free
times are added; no existing doctor, time or appointment is changed. Re-runnable: a time that
exists (free, booked or blocked) is left as it is. Run it again whenever the times have run out.
Refused in production. One transaction, audited (`dev.specialties_seeded`, counts only)."""

from __future__ import annotations

import argparse
import datetime as dt
from collections.abc import Sequence

import psycopg
from psycopg.types.json import Jsonb

from services.safety.provenance import CLINIC_TZ

DOCTORS_EACH = 2
SLOT_MINUTES = 20
# clinic-local starting hours: morning, afternoon and evening, so "subah / shaam" find something
HOURS = ((9, 0), (9, 20), (10, 0), (10, 30), (11, 30), (14, 0), (15, 0), (17, 0), (18, 30))
DOCTORS: dict[str, tuple[tuple[str, str], tuple[str, str]]] = {
    "general_practice": (("Dr Demo Bilal", "ڈاکٹر ڈیمو بلال"), ("Dr Demo Rabia", "ڈاکٹر ڈیمو رابعہ")),  # noqa: E501
    "internal_medicine": (("Dr Demo Waqas", "ڈاکٹر ڈیمو وقاص"), ("Dr Demo Saima", "ڈاکٹر ڈیمو صائمہ")),  # noqa: E501
    "paediatrics": (("Dr Demo Mahnoor", "ڈاکٹر ڈیمو ماہ نور"), ("Dr Demo Tariq", "ڈاکٹر ڈیمو طارق")),  # noqa: E501
    "gynaecology": (("Dr Demo Nargis", "ڈاکٹر ڈیمو نرگس"), ("Dr Demo Shazia", "ڈاکٹر ڈیمو شازیہ")),  # noqa: E501
    "cardiology": (("Dr Demo Kamran", "ڈاکٹر ڈیمو کامران"), ("Dr Demo Lubna", "ڈاکٹر ڈیمو لبنیٰ")),  # noqa: E501
    "dermatology": (("Dr Demo Hina", "ڈاکٹر ڈیمو حنا"), ("Dr Demo Junaid", "ڈاکٹر ڈیمو جنید")),  # noqa: E501
    "ent": (("Dr Demo Faisal", "ڈاکٹر ڈیمو فیصل"), ("Dr Demo Uzma", "ڈاکٹر ڈیمو عظمیٰ")),  # noqa: E501
    "ophthalmology": (("Dr Demo Parveen", "ڈاکٹر ڈیمو پروین"), ("Dr Demo Zubair", "ڈاکٹر ڈیمو زبیر")),  # noqa: E501
    "orthopaedics": (("Dr Demo Yasir", "ڈاکٹر ڈیمو یاسر"), ("Dr Demo Gulnaz", "ڈاکٹر ڈیمو گلناز")),  # noqa: E501
    "psychiatry": (("Dr Demo Amber", "ڈاکٹر ڈیمو عنبر"), ("Dr Demo Omer", "ڈاکٹر ڈیمو عمر")),  # noqa: E501
    "endocrinology": (("Dr Demo Iqra", "ڈاکٹر ڈیمو اقرا"), ("Dr Demo Rehan", "ڈاکٹر ڈیمو ریحان")),  # noqa: E501
}  # fmt: skip
# Doctors made by automated tests are not counted and get no times.
_TEST_NAMES = r"^Dr (Esynth|E2E|Seed|Test)\M"


def seed(conn: psycopg.Connection, days: int, now: dt.datetime | None = None) -> dict[str, dict]:
    """Inside the caller's transaction (superuser connection). Returns counts per specialty."""
    now = now or dt.datetime.now(CLINIC_TZ)
    today = now.astimezone(CLINIC_TZ).date()
    dates = [d for n in range(days) if (d := today + dt.timedelta(days=n)).weekday() != 6]
    out: dict[str, dict] = {}
    for spec, names in DOCTORS.items():
        have = [r[0] for r in conn.execute(
            "SELECT id FROM clinic.providers WHERE active AND specialty = %s "
            "AND display_name !~ %s ORDER BY created_at, id LIMIT %s",
            (spec, _TEST_NAMES, DOCTORS_EACH)).fetchall()]  # fmt: skip
        added = 0
        for name, name_ur in names:
            if len(have) >= DOCTORS_EACH:
                break
            known = conn.execute("SELECT 1 FROM clinic.providers WHERE display_name = %s",
                                 (name,)).fetchone()  # fmt: skip
            if known:  # there already (counted above), or switched off by staff: left as it is
                continue
            have.append(conn.execute(
                "INSERT INTO clinic.providers (display_name, display_name_ur, specialty) "
                "VALUES (%s, %s, %s) RETURNING id", (name, name_ur, spec),
            ).fetchone()[0])  # fmt: skip
            added += 1
        times = 0
        for pid in have:
            for day in dates:
                for h, m in HOURS:
                    start = dt.datetime.combine(day, dt.time(h, m), CLINIC_TZ)
                    if start <= now:
                        continue
                    end = start + dt.timedelta(minutes=SLOT_MINUTES)
                    # never over a time the doctor already has, whatever its status
                    times += conn.execute(
                        "INSERT INTO clinic.slots (provider_id, starts_at, ends_at) "
                        "SELECT %(p)s, %(s)s, %(e)s WHERE NOT EXISTS (SELECT 1 FROM clinic.slots "
                        "WHERE provider_id = %(p)s AND starts_at < %(e)s AND ends_at > %(s)s) "
                        "ON CONFLICT DO NOTHING", {"p": pid, "s": start, "e": end},
                    ).rowcount  # fmt: skip
        out[spec] = {"doctors_added": added, "doctors": len(have), "times_added": times}
    conn.execute(
        "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
        "details) VALUES ('system', 'seed_specialties', 'dev.specialties_seeded', 'provider', "
        "'synthetic', %s)", (Jsonb({"days": days, "specialties": out}),))  # fmt: skip
    return out


def main(argv: Sequence[str] | None = None) -> int:
    from services.api.settings import get_settings  # noqa: PLC0415

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=14, choices=range(1, 61), metavar="1-60")
    ap.add_argument("--dry-run", action="store_true", help="show the counts, change nothing")
    ap.add_argument("--db", default=None)
    args = ap.parse_args(argv)
    settings = get_settings()
    if settings.clinic_deploy_profile == "production":
        raise SystemExit("dev/test only: synthetic doctors are never added in production")
    db = args.db or settings.clinic_db_name
    with (psycopg.connect(**settings.conn_kwargs("superuser", db)) as conn,
          conn.transaction(force_rollback=args.dry_run)):  # fmt: skip
        out = seed(conn, args.days)
    for spec, n in out.items():
        print(f"{spec:18} doctors {n['doctors']} (+{n['doctors_added']}), free times "
              f"+{n['times_added']}")  # fmt: skip
    print("dry run: nothing changed" if args.dry_run else "done (audited)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
