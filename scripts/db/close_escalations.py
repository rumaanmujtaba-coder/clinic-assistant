"""DEVELOPMENT ONLY: close every open escalation raised before a date, as a named clinician.

    uv run python -m scripts.db.close_escalations --before 2026-12-23 \
        --reason "..." --clinician USERNAME [--apply] [--db NAME]

Owner item A-7 (2026-12-23): clears test escalations left open by manual testing.

- Refused when CLINIC_DEPLOY_PROFILE=production (like seed_templates / the seed profile).
- Without --apply it is a DRY RUN: it prints how many open escalations were raised before the
  date (clinic local midnight, PKT) and, for each, id, severity, channel and raised_at. No PHI is
  printed, and nothing is written.
- With --apply it prints the same list, then asks for the clinician's password (interactive
  prompt; never an argument, never logged). The account must exist, be active and have role
  `clinician`. A short-lived session is opened for it (audited `auth.login`, tool recorded),
  every escalation is closed through clinic.resolve_escalation() with the one written reason
  (each gets its OWN resolution row and its OWN `escalation.resolved` audit entry; the
  escalation rows never change, CLAUDE.md rule 2), and the session is revoked (`auth.logout`).
- Only escalations that are still open when they are closed are touched; an escalation that a
  clinician closed in the meantime is skipped.
"""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
from collections.abc import Callable, Sequence

import psycopg
from psycopg.types.json import Jsonb

TOOL = "close_escalations"
SESSION_MINUTES = 10


class Refused(SystemExit):
    """The command refuses to run (production profile, bad account, empty reason...)."""


def _cutoff(day: dt.date) -> dt.datetime:
    from services.safety.provenance import CLINIC_TZ

    return dt.datetime.combine(day, dt.time(0, 0), CLINIC_TZ)


def find_open(conn: psycopg.Connection, before: dt.date) -> list[tuple]:
    """(id, severity, channel, raised_at) of every OPEN escalation raised before `before`."""
    return conn.execute(
        "SELECT e.id, e.severity, COALESCE(c.channel, e.channel), e.raised_at "
        "FROM clinic.escalation_status e "
        "LEFT JOIN clinic.chat_conversations c ON c.ref = e.conversation_ref "
        "WHERE e.is_open AND e.raised_at < %s ORDER BY e.raised_at, e.id",
        (_cutoff(before),),
    ).fetchall()


def run(
    conn: psycopg.Connection,
    *,
    before: dt.date,
    reason: str,
    clinician: str,
    apply: bool,
    deploy_profile: str,
    read_password: Callable[[str], str] = getpass.getpass,
    out: Callable[[str], None] = print,
) -> int:
    """Returns the number of escalations closed (0 for a dry run)."""
    from services.api.security import new_session_token, token_sha256, verify_password

    if deploy_profile == "production":
        raise Refused("close_escalations is a development tool; refused in production")
    reason = reason.strip()
    if len(reason) < 3:
        raise Refused("a written reason is required (at least 3 characters)")
    user = conn.execute(
        "SELECT id, password_hash, role, is_active FROM clinic.users WHERE username = %s",
        (clinician.lower(),),
    ).fetchone()
    if user is None or user[2] != "clinician" or not user[3]:
        raise Refused(f"{clinician!r} is not an active clinician account")
    uid, pw_hash = user[0], user[1]

    rows = find_open(conn, before)
    out(f"open escalations raised before {before.isoformat()} (PKT): {len(rows)}")
    for eid, severity, channel, raised_at in rows:
        out(f"  {eid}  {severity:<9}  {channel:<6}  {raised_at.isoformat()}")
    if not apply:
        out("dry run: nothing was written (add --apply to close them)")
        return 0
    if not rows:
        return 0

    if not verify_password(pw_hash, read_password(f"password for clinician {clinician}: ")):
        raise Refused("wrong password; nothing was written")

    token = new_session_token()
    sid = conn.execute(
        "INSERT INTO clinic.auth_sessions (user_id, token_sha256, expires_at) "
        "VALUES (%s, %s, now() + make_interval(mins => %s)) RETURNING id",
        (uid, token_sha256(token), SESSION_MINUTES),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
        "details) VALUES ('user', %s, 'auth.login', 'auth_session', %s, %s)",
        (str(uid), str(sid), Jsonb({"role": "clinician", "tool": TOOL})),
    )
    closed = 0
    try:
        for eid, _sev, _ch, _at in rows:
            with conn.transaction():
                still_open = conn.execute(
                    "SELECT is_open FROM clinic.escalation_status WHERE id = %s", (eid,)
                ).fetchone()[0]
                if not still_open:
                    out(f"  skipped (already closed): {eid}")
                    continue
                conn.execute("SELECT clinic.resolve_escalation(%s, %s, %s)", (eid, token, reason))
            closed += 1
    finally:
        conn.execute(
            "UPDATE clinic.auth_sessions SET revoked_at = now() WHERE id = %s AND revoked_at "
            "IS NULL",
            (sid,),
        )
        conn.execute(
            "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
            "details) VALUES ('user', %s, 'auth.logout', 'user', %s, %s)",
            (str(uid), str(uid), Jsonb({"tool": TOOL, "closed": closed})),
        )
    out(f"closed {closed} escalation(s); each has its own resolution row and audit entry")
    return closed


def main(argv: Sequence[str] | None = None) -> int:
    from services.api.settings import get_settings

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--before", required=True, type=dt.date.fromisoformat,
                    help="close escalations raised before this date (YYYY-MM-DD, PKT)")  # fmt: skip
    ap.add_argument("--reason", required=True, help="one written reason, recorded on each")
    ap.add_argument("--clinician", required=True, help="username of an active clinician")
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--db", default=None)
    args = ap.parse_args(argv)
    settings = get_settings()
    if settings.clinic_deploy_profile == "production":
        raise Refused("close_escalations is a development tool; refused in production")
    db = args.db or settings.clinic_db_name
    with psycopg.connect(**settings.conn_kwargs("superuser", db), autocommit=True) as conn:
        run(
            conn,
            before=args.before,
            reason=args.reason,
            clinician=args.clinician,
            apply=args.apply,
            deploy_profile=settings.clinic_deploy_profile,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
