"""Deactivate a user account, audited (owner decision 2026-12-07; ADR 0018 §8.8; H03-C9).

    uv run python -m scripts.db.deactivate_user --username NAME --reason "..." \
        [--requested-by NAME] [--db NAME]

Through `clinic.deactivate_user` (migration 0008): an append-only deactivation record with the
reason (>= 20 characters), `is_active = false`, every open session revoked, an audit entry
(`user.deactivated`). A deactivated account cannot log in (services.api.auth), cannot act through
a session (`clinic.actor_from_session`), cannot approve or override, and no longer counts as an
override approver (the override stops taking effect). It cannot be re-activated. Operator tool
(database owner connection); prints the username only.
"""

from __future__ import annotations

import argparse
import getpass
from collections.abc import Sequence

import psycopg


def main(argv: Sequence[str] | None = None) -> int:
    from services.api.settings import get_settings

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--username", required=True)
    ap.add_argument("--reason", required=True)
    ap.add_argument("--requested-by", default=None, help="who asked for it (recorded)")
    ap.add_argument("--db", default=None)
    args = ap.parse_args(argv)
    settings = get_settings()
    db = args.db or settings.clinic_db_name
    actor = f"deactivate_user:{getpass.getuser()}"
    if args.requested_by:
        actor += f" (requested by {args.requested_by})"
    with psycopg.connect(**settings.conn_kwargs("superuser", db), autocommit=True) as conn:
        conn.execute(
            "SELECT clinic.deactivate_user(%s, %s, %s)", (args.username, args.reason, actor)
        )
    print(f"account deactivated: {args.username}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
