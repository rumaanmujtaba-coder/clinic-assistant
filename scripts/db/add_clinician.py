"""Create a personal clinician account, interactively (dev/test; ADR 0018 §8).

    uv run python -m scripts.db.add_clinician --username NAME --display-name "Full name" [--db NAME]

For the two-person template guard override each approver needs their own account. The person
the account is for types its password twice at a hidden prompt (never on a command line, in a
file or in chat; CLAUDE.md rules 12 and 14). Refused in production (accounts there come from the
clinic's user administration) and without a terminal. Audited (`user.created`). Prints the
username only.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from collections.abc import Sequence

import psycopg
from psycopg.types.json import Jsonb

MIN_PASSWORD = 12


def main(argv: Sequence[str] | None = None) -> int:
    from services.api.security import hash_password
    from services.api.settings import get_settings

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--username", required=True)
    ap.add_argument("--display-name", required=True)
    ap.add_argument("--db", default=None)
    args = ap.parse_args(argv)
    settings = get_settings()
    if settings.clinic_deploy_profile == "production":
        raise SystemExit("dev/test only: production accounts come from user administration")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SystemExit("interactive only: the account holder types their own password")
    pw = getpass.getpass(f"New password for {args.username}: ")
    if len(pw) < MIN_PASSWORD or pw != getpass.getpass("Repeat it: "):
        raise SystemExit(f"passwords differ or shorter than {MIN_PASSWORD} characters")
    db = args.db or settings.clinic_db_name
    with psycopg.connect(**settings.conn_kwargs("superuser", db)) as conn, conn.transaction():
        uid = conn.execute(
            "INSERT INTO clinic.users (username, password_hash, role, display_name) "
            "VALUES (%s, %s, 'clinician', %s) RETURNING id",
            (args.username, hash_password(pw), args.display_name),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
            "details) VALUES ('system', 'add_clinician', 'user.created', 'user', %s, %s)",
            (str(uid), Jsonb({"role": "clinician"})),
        )
    print(f"clinician account created: {args.username}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
