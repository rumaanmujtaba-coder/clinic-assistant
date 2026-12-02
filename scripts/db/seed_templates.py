"""Load the template catalog into the database through the SEED PROFILE (dev/test only).

    uv run python -m scripts.db.seed_templates [--db NAME] [--approver USERNAME]

services/safety/templates/catalog.yaml is the seed source (ADR 0013 §5). Every version is
inserted as a draft and approved by clinic.seed_approve_template, labelled
`seed_profile_unguarded` (no model guard exists until Phase 5 part 2). Such approvals take
effect only while the seed profile is installed, and this script refuses to run when
CLINIC_DEPLOY_PROFILE=production. Idempotent. Prints keys and statuses only.
"""

from __future__ import annotations

import argparse

import psycopg

from services.api.settings import get_settings
from services.safety.pg import seed_catalog
from services.safety.templates.registry import load_catalog


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=None)
    ap.add_argument("--approver", default="clinician", help="username of an active clinician")
    args = ap.parse_args()
    settings = get_settings()
    if settings.clinic_deploy_profile == "production":
        raise SystemExit("seed_templates is never run in production (ADR 0013 §5)")
    db = args.db or settings.clinic_db_name
    with psycopg.connect(**settings.conn_kwargs("superuser", db), autocommit=True) as conn:
        row = conn.execute(
            "SELECT id FROM clinic.users WHERE username = %s AND role = 'clinician' AND is_active",
            (args.approver,),
        ).fetchone()
        if row is None:
            raise SystemExit(
                f"no active clinician {args.approver!r}: run scripts.db.seed_users first"
            )
        result = seed_catalog(
            conn, row[0], load_catalog(), deploy_profile=settings.clinic_deploy_profile
        )
    for key, status in result.items():
        print(f"{key}: {status} (seed_profile_unguarded)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
