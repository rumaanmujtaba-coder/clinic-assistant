"""Create a staff account (front desk, nurse, clinician or admin), interactively and audited
(owner item L-4, ADR 0039 §6).

    uv run python -m scripts.db.add_staff --username NAME --role front_desk|nurse|clinician|admin \
        --display-name "Full name" [--requested-by NAME] [--db NAME]

The person the account is for types its password twice at a hidden prompt: never on a command
line, in a file, a log or chat (CLAUDE.md rules 12 and 14). At least 12 characters. Refused
without a terminal and in the production profile (accounts there come from the clinic's user
administration). In one transaction it refuses a username that exists (any role, active or not;
a deactivated account is never re-used), creates the account and writes `user.created` (role,
who ran it); never the password or its hash. Prints the username and role only.

Patients never get an account here: patient access is by MRN + date of birth + SMS code.
"""

from __future__ import annotations

import argparse
import getpass
import re
import sys
from collections.abc import Callable, Sequence

import psycopg
from psycopg.types.json import Jsonb

MIN_PASSWORD = 12
STAFF_ROLES = ("front_desk", "nurse", "clinician", "admin")
_USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")


class Refused(Exception):
    """The account was not created; nothing was changed."""


def run(conn: psycopg.Connection, username: str, role: str, display_name: str, password: str,
        actor: str, hasher: Callable[[str], str]) -> str:  # fmt: skip
    """Create the account; returns its id. Raises Refused (nothing written)."""
    username = username.strip().lower()  # sign-in lower-cases the username too
    display_name = " ".join(display_name.split())
    if role not in STAFF_ROLES:
        raise Refused(f"role must be one of {', '.join(STAFF_ROLES)}")
    if not _USERNAME.match(username):
        raise Refused("username: 3-64 characters, a-z 0-9 . _ - (starting with a letter or digit)")
    if not 3 <= len(display_name) <= 120:
        raise Refused("display name: 3-120 characters")
    if len(password) < MIN_PASSWORD:
        raise Refused(f"the password must have at least {MIN_PASSWORD} characters")
    if password.strip().lower() in (username, display_name.lower()):
        raise Refused("the password must not be the username or the display name")
    with conn.transaction():
        if conn.execute("SELECT 1 FROM clinic.users WHERE username = %s", (username,)).fetchone():
            raise Refused("that username already exists")
        uid = conn.execute(
            "INSERT INTO clinic.users (username, password_hash, role, display_name) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (username, hasher(password), role, display_name),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
            "details) VALUES ('system', %s, 'user.created', 'user', %s, %s)",
            (actor[:120], str(uid), Jsonb({"role": role, "tool": "add_staff"})),
        )
    return str(uid)


def main(argv: Sequence[str] | None = None) -> int:
    from services.api.security import hash_password
    from services.api.settings import get_settings

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--username", required=True)
    ap.add_argument("--role", required=True, choices=STAFF_ROLES)
    ap.add_argument("--display-name", required=True)
    ap.add_argument("--requested-by", default=None, help="who asked for it (recorded)")
    ap.add_argument("--db", default=None)
    args = ap.parse_args(argv)
    settings = get_settings()
    if settings.clinic_deploy_profile == "production":
        raise SystemExit("dev/test only: production accounts come from user administration")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SystemExit("interactive only: the account holder types their own password")
    pw = getpass.getpass(f"New password for {args.username} (at least {MIN_PASSWORD} characters): ")
    if pw != getpass.getpass("Repeat it: "):
        raise SystemExit("the two passwords differ; nothing was changed")
    actor = f"add_staff:{getpass.getuser()}"
    if args.requested_by:
        actor += f" (requested by {args.requested_by})"
    db = args.db or settings.clinic_db_name
    with psycopg.connect(**settings.conn_kwargs("superuser", db), autocommit=True) as conn:
        try:
            run(conn, args.username, args.role, args.display_name, pw, actor, hash_password)
        except Refused as exc:
            raise SystemExit(f"refused: {exc}; nothing was changed") from None
    print(f"{args.role} account created: {args.username.strip().lower()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
