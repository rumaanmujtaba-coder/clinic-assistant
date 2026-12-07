"""Withdraw a template approval, audited (owner decision 2026-12-07; ADR 0018 §8.7; H03-C9).

    uv run python -m services.approval_tool.withdraw --key KEY --version N --approver USERNAME \
        --reason "..." [--db NAME]

Moves an APPROVED template version to `withdrawn` through `clinic.withdraw_template_approval`
(migration 0008): an append-only withdrawal row with the written reason (>= 20 characters), every
override row of that version marked superseded (append-only; the original rows are never
changed), and an audit entry. A withdrawn version never takes effect; patients then get the
interim fallback for that purpose (for `safety.emergency_advice`: staff alerts + the approved
`safety.ai_unavailable_handoff`, ADR 0018 §7.2). Re-approval is a new version.

Interactive only: shows the version, asks the approver to type the key to confirm and to enter
THEIR OWN password (never on the command line or in chat; rule 12). No model is called.
"""

from __future__ import annotations

import argparse
import getpass
import sys
import uuid
from collections.abc import Sequence

import psycopg

from services.approval_tool.override import password_session

MIN_REASON = 20


def find_version(conn: psycopg.Connection, key: str, version: int) -> tuple[uuid.UUID, str, str]:
    row = conn.execute(
        "SELECT tv.id, tv.state, coalesce(tv.approval_basis, 'model_guard') "
        "FROM clinic.template_versions tv JOIN clinic.templates t ON t.id = tv.template_id "
        "WHERE t.key = %s AND tv.version = %s",
        (key, version),
    ).fetchone()
    if row is None:
        raise SystemExit(f"{key} v{version}: no such template version")
    return row[0], row[1], row[2]


def run_withdraw(
    conn: psycopg.Connection, key: str, version: int, token: str, reason: str
) -> uuid.UUID:
    """Core (the CLI adds the interactive parts). Database errors propagate."""
    tv_id, _state, _basis = find_version(conn, key, version)
    return conn.execute(
        "SELECT clinic.withdraw_template_approval(%s, %s, %s)", (tv_id, token, reason)
    ).fetchone()[0]


def main(argv: Sequence[str] | None = None) -> int:
    from services.api.settings import get_settings

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--key", required=True)
    ap.add_argument("--version", required=True, type=int)
    ap.add_argument("--approver", required=True, help="your clinician username (YOUR password)")
    ap.add_argument("--reason", default=None, help="written reason (asked for if omitted)")
    ap.add_argument("--db", default=None)
    args = ap.parse_args(argv)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SystemExit("interactive only: the owner runs this in their own terminal")
    settings = get_settings()
    db = args.db or settings.clinic_db_name
    with psycopg.connect(**settings.conn_kwargs("superuser", db), autocommit=True) as conn:
        tv_id, state, basis = find_version(conn, args.key, args.version)
        print(f"\nTemplate {args.key} v{args.version}: state {state}, approval basis {basis}")
        if state != "approved":
            print("Only an approved version can be withdrawn.")
            return 3
        reason = args.reason or input(f"Written reason (>= {MIN_REASON} characters):\n> ")
        reason = reason.strip()
        print(f"Reason: {reason}")
        if len(reason) < MIN_REASON:
            raise SystemExit("reason too short: nothing recorded")
        if input(f"Type the template key to confirm ({args.key}): ").strip() != args.key:
            raise SystemExit("not confirmed: nothing recorded")
        token, sid = password_session(conn, args.approver, getpass.getpass)
        try:
            wid = run_withdraw(conn, args.key, args.version, token, reason)
        finally:
            conn.execute("UPDATE clinic.auth_sessions SET revoked_at = now() WHERE id = %s", (sid,))
        n = conn.execute(
            "SELECT count(*) FROM clinic.template_override_supersessions WHERE withdrawal_id = %s",
            (wid,),
        ).fetchone()[0]
    print(f"{args.key} v{args.version}: withdrawn ({tv_id}); {n} override row(s) marked superseded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
