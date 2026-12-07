"""DEV/TEST ONLY: synthetic fixture for the front-desk Playwright flows through the gateway.

    uv run python -m scripts.db.seed_frontdesk_e2e [--db NAME]

Creates, as the operator (superuser), a fresh run's worth of SYNTHETIC data (rule 6): one
provider (general_practice) with 12 open slots two days ahead, 6 patients with fake numbers
(+9200…), and a front-desk account with a random password. Approves the Phase 6 part 2a
templates through the seed profile if they are not approved yet (ADR 0013 §5: effective only
while the seed profile is installed; never in production).

Writes `apps/web/.e2e-fixture.json` (gitignored; holds the generated password, never printed
or committed; rule 12). Refuses CLINIC_DEPLOY_PROFILE=production.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import secrets
import string
from pathlib import Path

import psycopg

from services.api.security import hash_password
from services.api.settings import REPO, get_settings
from services.safety.pg import seed_catalog
from services.safety.provenance import CLINIC_TZ
from services.safety.templates.registry import TemplateError, load_catalog

NEW_KEYS = (
    "booking.confirmed_sms",
    "booking.rescheduled_sms",
    "booking.cancelled_sms",
    "waitlist.offer_sms",
)
FIXTURE = REPO / "apps" / "web" / ".e2e-fixture.json"


def _letters(n: int) -> str:
    return "".join(secrets.choice(string.ascii_lowercase) for _ in range(n))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=None)
    ap.add_argument("--out", type=Path, default=FIXTURE)
    args = ap.parse_args()
    settings = get_settings()
    if settings.clinic_deploy_profile == "production":
        raise SystemExit("seed_frontdesk_e2e is never run in production")
    db = args.db or settings.clinic_db_name
    run = _letters(6)
    with psycopg.connect(
        **settings.conn_kwargs("superuser", db), autocommit=True, options="-c search_path=clinic"
    ) as conn:
        approver = conn.execute(
            "SELECT id FROM users WHERE role = 'clinician' AND is_active "
            "ORDER BY created_at LIMIT 1"
        ).fetchone()
        if approver is None:
            raise SystemExit("no active clinician: run scripts.db.seed_users first")
        cat = load_catalog()
        for key in NEW_KEYS:
            try:
                seed_catalog(conn, approver[0], {key: cat[key]}, deploy_profile="dev")
            except TemplateError as exc:
                print(f"{key}: not seeded ({exc.code})")
        provider_name = f"Dr Esynth {run.capitalize()}"
        pid = conn.execute(
            "INSERT INTO providers (display_name, specialty) VALUES (%s, 'general_practice') "
            "RETURNING id",
            (provider_name,),
        ).fetchone()[0]
        day = dt.date.today() + dt.timedelta(days=2)
        base = dt.datetime.combine(day, dt.time(9, 0), CLINIC_TZ)
        for i in range(12):
            start = base + dt.timedelta(minutes=20 * i)
            conn.execute(
                "INSERT INTO slots (provider_id, starts_at, ends_at) VALUES (%s, %s, %s)",
                (pid, start, start + dt.timedelta(minutes=20)),
            )
        patients = []
        for i in range(6):
            mrn = f"SYN-E2E-{run.upper()}-{i}"
            phone = "+9200" + "".join(secrets.choice(string.digits) for _ in range(8))
            dob = dt.date(1970 + 3 * i, 1 + i, 3 + i)
            conn.execute(
                "INSERT INTO patients (mrn, given_name, family_name, date_of_birth, phone) "
                "VALUES (%s, 'Esynth', %s, %s, %s)",
                (mrn, f"Run{run.capitalize()}{i}", dob, phone),
            )
            patients.append(
                {
                    "mrn": mrn,
                    "phone": phone,
                    "dob": dob.isoformat(),
                    "name": f"Esynth Run{run.capitalize()}{i}",
                }
            )
        username = f"e2e.frontdesk.{run}"
        password = secrets.token_urlsafe(18)
        conn.execute(
            "INSERT INTO users (username, password_hash, role, display_name) "
            "VALUES (%s, %s, 'front_desk', 'E2E Front Desk')",
            (username, hash_password(password)),
        )
    fixture = {
        "frontdesk": {"username": username, "password": password},
        "patients": patients,
        "specialty": "general_practice",
        "provider_id": str(pid),
        "provider_name": provider_name,
        "date": day.isoformat(),
    }
    args.out.write_text(json.dumps(fixture, indent=2) + "\n", encoding="utf-8")
    os.chmod(args.out, 0o600)
    print(f"run {run}: provider, 12 slots on {day}, 6 patients, front-desk user -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
