"""Reset a staff account's password, owner-run and audited (owner item A-13, 2026-12-23; ADR 0037).

    uv run python -m scripts.db.reset_password --username NAME [--requested-by NAME] [--db NAME]

The new password is typed twice at a hidden prompt by the person at the terminal (never on a
command line, in a file, a log or chat; CLAUDE.md rules 12 and 14). At least 12 characters. In
one transaction the script:
- refuses an unknown account and a deactivated one (a deactivated account stays deactivated;
  it is never brought back by a password reset);
- stores the new password hash;
- revokes every open session of that account (it must log in again everywhere);
- writes an audit entry `user.password_reset` (role, sessions revoked, who ran it); never the
  password or its hash.
Operator tool (database owner connection); interactive only; prints the username only.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from collections.abc import Callable, Sequence

import psycopg
from psycopg.types.json import Jsonb

MIN_PASSWORD = 12


class Refused(Exception):
    """The reset was refused; nothing was changed."""


def run(conn: psycopg.Connection, username: str, password: str, actor: str,
        hasher: Callable[[str], str]) -> int:  # fmt: skip
    """Reset `username`'s password; returns the number of sessions revoked."""
    if len(password) < MIN_PASSWORD:
        raise Refused(f"the password must have at least {MIN_PASSWORD} characters")
    with conn.transaction():
        row = conn.execute(
            "SELECT u.id, u.role, u.is_active, EXISTS (SELECT 1 FROM clinic.user_deactivations d "
            "WHERE d.user_id = u.id) FROM clinic.users u WHERE u.username = %s FOR UPDATE",
            (username,),
        ).fetchone()
        if row is None:
            raise Refused("unknown account")
        uid, role, active, deactivated = row
        if deactivated or not active:
            raise Refused("the account is deactivated: its password is not reset")
        conn.execute(
            "UPDATE clinic.users SET password_hash = %s WHERE id = %s", (hasher(password), uid)
        )
        n = conn.execute(
            "UPDATE clinic.auth_sessions SET revoked_at = clock_timestamp() "
            "WHERE user_id = %s AND revoked_at IS NULL",
            (uid,),
        ).rowcount
        conn.execute(
            "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
            "details) VALUES ('system', %s, 'user.password_reset', 'user', %s, %s)",
            (actor, str(uid), Jsonb({"role": role, "sessions_revoked": n})),
        )
    return n


def main(argv: Sequence[str] | None = None) -> int:
    from services.api.security import hash_password
    from services.api.settings import get_settings

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--username", required=True)
    ap.add_argument("--requested-by", default=None, help="who asked for it (recorded)")
    ap.add_argument("--db", default=None)
    args = ap.parse_args(argv)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SystemExit("interactive only: the new password is typed at a hidden prompt")
    pw = getpass.getpass(f"New password for {args.username}: ")
    if pw != getpass.getpass("Repeat it: "):
        raise SystemExit("the two passwords differ; nothing was changed")
    settings = get_settings()
    db = args.db or settings.clinic_db_name
    actor = f"reset_password:{getpass.getuser()}"
    if args.requested_by:
        actor += f" (requested by {args.requested_by})"
    with psycopg.connect(**settings.conn_kwargs("superuser", db), autocommit=True) as conn:
        try:
            n = run(conn, args.username, pw, actor[:120], hash_password)
        except Refused as exc:
            raise SystemExit(f"refused: {exc}; nothing was changed") from None
    print(f"password reset: {args.username} ({n} session(s) signed out)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
