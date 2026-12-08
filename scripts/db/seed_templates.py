"""Load the template catalog into the database through the SEED PROFILE (dev/test only).

    uv run python -m scripts.db.seed_templates [--db NAME] [--approver USERNAME] [--keys K ...]
                                               [--no-resynth]

services/safety/templates/catalog.yaml is the seed source (ADR 0013 §5). Every version is
inserted as a draft and approved by clinic.seed_approve_template, labelled
`seed_profile_unguarded` (no model guard exists until Phase 5 part 2). Such approvals take
effect only while the seed profile is installed, and this script refuses to run when
CLINIC_DEPLOY_PROFILE=production. Idempotent. Prints keys and statuses only.
Voice-channel keys approved in this run get their template audio re-synthesised through
clinic-tts (services.speech.resynth; clinic-tts down = `pending` + warning + audit entry);
`--no-resynth` skips it.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

import psycopg

from services.api.settings import get_settings
from services.safety.pg import seed_catalog
from services.safety.templates.registry import load_catalog
from services.speech.resynth import resynthesise

NEWLY_APPROVED = ("inserted+approved", "approved")


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=None)
    ap.add_argument("--approver", default="clinician", help="username of an active clinician")
    ap.add_argument("--keys", nargs="+", default=None, help="seed only these catalog keys")
    ap.add_argument("--no-resynth", action="store_true", help="do not re-synthesise audio")
    args = ap.parse_args(argv)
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
        catalog = load_catalog()
        if args.keys:
            missing = sorted(set(args.keys) - set(catalog))
            if missing:
                raise SystemExit(f"not in the catalog: {', '.join(missing)}")
            catalog = {k: v for k, v in catalog.items() if k in args.keys}
        result = seed_catalog(conn, row[0], catalog, deploy_profile=settings.clinic_deploy_profile)
        for key, status in result.items():
            print(f"{key}: {status} (seed_profile_unguarded)")
        newly = [k for k, st in result.items() if st in NEWLY_APPROVED]
        if newly and not args.no_resynth:
            for o in resynthesise(conn, newly, deploy_profile=settings.clinic_deploy_profile):
                print(f"{o.key} v{o.version}: template audio {o.status} ({o.code})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
