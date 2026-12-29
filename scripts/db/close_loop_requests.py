"""DEVELOPMENT ONLY: close the repeated staff requests made by the silent-call loop (ADR 0041 §5).

    uv run python -m scripts.db.close_loop_requests --user USERNAME --reason "..." \
        [--apply] [--db NAME]

Before ADR 0041 a call left open and silent asked for staff again every few seconds (one call:
1,317 requests in 5 hours). This closes the repeats and nothing else.

- Refused when CLINIC_DEPLOY_PROFILE=production.
- Selected: `voice_staff_requested` alerts of severity `review`, each written together with a
  `staff_requested` call event whose method is `no_response` (nobody pressed a key or asked), in a
  call that has ENDED and has no escalation and no emergency alert. The FIRST such request of each
  call stays open: the corrected code makes one per call too.
- Never selected: a request the caller made, an emergency, an escalation (only a clinician
  resolves those, CLAUDE.md rule 2), a call still in progress.
- Without --apply it is a DRY RUN: counts per call, nothing written. No PHI is printed.
- With --apply it asks for the password of USERNAME (an active front_desk or clinician account;
  interactive, never an argument, never logged). Every request gets its OWN `callback_outcomes`
  row ("done") and its OWN audit entry `frontdesk.loop_request_closed` with the reason. The alert
  rows are append-only and never change. Re-runnable: a closed request is skipped.
"""

from __future__ import annotations

import argparse
import getpass
from collections import defaultdict
from collections.abc import Callable, Sequence

import psycopg
from psycopg.types.json import Jsonb

TOOL = "close_loop_requests"
ROLES = ("front_desk", "clinician")
# The alert is written right after its call event, on the same connection.
PAIR_WINDOW = "1 second"

_FIND = """
WITH paired AS (
  SELECT a.id, a.created_at, a.patient_id, c.id AS conv,
         row_number() OVER (PARTITION BY c.id ORDER BY a.created_at, a.id) AS n
    FROM clinic.staff_alerts a
    JOIN clinic.chat_conversations c
      ON encode(sha256(convert_to(c.ref, 'UTF8')), 'hex') = a.session_ref_sha256
   WHERE a.kind = 'voice_staff_requested' AND a.severity = 'review'
     AND a.reason_codes = ARRAY['voice.staff_requested'] AND a.escalation_id IS NULL
     AND EXISTS (SELECT 1 FROM clinic.voice_call_events v
                  WHERE v.conversation_id = c.id AND v.kind = 'staff_requested'
                    AND v.detail ->> 'method' = 'no_response'
                    AND v.created_at BETWEEN a.created_at - %(w)s::interval AND a.created_at)
     AND NOT EXISTS (SELECT 1 FROM clinic.voice_call_events v
                  WHERE v.conversation_id = c.id AND v.kind = 'staff_requested'
                    AND v.detail ->> 'method' IS DISTINCT FROM 'no_response'
                    AND v.created_at BETWEEN a.created_at - %(w)s::interval AND a.created_at)
     AND EXISTS (SELECT 1 FROM clinic.voice_call_events v
                  WHERE v.conversation_id = c.id AND v.kind = 'call_ended')
     AND NOT EXISTS (SELECT 1 FROM clinic.escalations e WHERE e.conversation_ref = c.ref)
     AND NOT EXISTS (SELECT 1 FROM clinic.staff_alerts x
                  WHERE x.session_ref_sha256 = a.session_ref_sha256 AND x.severity = 'emergency')
)
SELECT p.id, p.conv, p.created_at, p.patient_id FROM paired p
 WHERE p.n > 1 AND NOT EXISTS (SELECT 1 FROM clinic.callback_outcomes o WHERE o.alert_id = p.id)
 ORDER BY p.created_at, p.id
"""


class Refused(SystemExit):
    """The command refuses to run (production profile, bad account, empty reason...)."""


def find_repeats(conn: psycopg.Connection) -> list[tuple]:
    """(alert id, conversation id, created_at, patient_id) of every open repeated request."""
    return conn.execute(_FIND, {"w": PAIR_WINDOW}).fetchall()


def run(
    conn: psycopg.Connection,
    *,
    username: str,
    reason: str,
    apply: bool,
    deploy_profile: str,
    read_password: Callable[[str], str] = getpass.getpass,
    out: Callable[[str], None] = print,
) -> int:
    """Returns the number of requests closed (0 for a dry run). `conn` must be autocommit."""
    from services.api.security import verify_password

    if deploy_profile == "production":
        raise Refused(f"{TOOL} is a development tool; refused in production")
    reason = reason.strip()
    if len(reason) < 3:
        raise Refused("a written reason is required (at least 3 characters)")
    user = conn.execute(
        "SELECT id, password_hash, role, is_active FROM clinic.users WHERE username = %s",
        (username.lower(),),
    ).fetchone()
    if user is None or user[2] not in ROLES or not user[3]:
        raise Refused(f"{username!r} is not an active front_desk or clinician account")

    rows = find_repeats(conn)
    calls: dict = defaultdict(list)
    for _aid, conv, at, _pid in rows:
        calls[conv].append(at)
    out(f"repeated staff requests of silent calls: {len(rows)} in {len(calls)} call(s)")
    for conv, ats in calls.items():
        out(f"  call {conv}  {len(ats):>5}  {min(ats).isoformat()} .. {max(ats).isoformat()}")
    out("the first request of each call, callers' own requests and emergencies stay as they are")
    if not apply:
        out("dry run: nothing was written (add --apply to close them)")
        return 0
    if not rows:
        return 0
    if not verify_password(user[1], read_password(f"password for {username}: ")):
        raise Refused("wrong password; nothing was written")

    closed = 0
    for aid, _conv, _at, patient_id in rows:
        with conn.transaction():
            oid = conn.execute(
                "INSERT INTO clinic.callback_outcomes (alert_id, outcome, actor_id) "
                "SELECT %s, 'done', %s WHERE NOT EXISTS "
                "(SELECT 1 FROM clinic.callback_outcomes WHERE alert_id = %s) RETURNING id",
                (aid, user[0], aid),
            ).fetchone()
            if oid is None:
                continue
            conn.execute(
                "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, "
                "entity_id, patient_id, details) VALUES ('user', %s, "
                "'frontdesk.loop_request_closed', 'staff_alert', %s, %s, %s)",
                (str(user[0]), str(aid), patient_id,
                 Jsonb({"tool": TOOL, "reason": reason, "callback_outcome_id": str(oid[0])})),
            )  # fmt: skip
        closed += 1
    out(f"closed {closed} request(s); each has its own outcome row and audit entry")
    return closed


def main(argv: Sequence[str] | None = None) -> int:
    from services.api.settings import get_settings

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--user", required=True, help="active front_desk or clinician username")
    ap.add_argument("--reason", required=True, help="one written reason, recorded on each")
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--db", default=None)
    args = ap.parse_args(argv)
    settings = get_settings()
    if settings.clinic_deploy_profile == "production":
        raise Refused(f"{TOOL} is a development tool; refused in production")
    db = args.db or settings.clinic_db_name
    with psycopg.connect(**settings.conn_kwargs("superuser", db), autocommit=True) as conn:
        run(
            conn,
            username=args.user,
            reason=args.reason,
            apply=args.apply,
            deploy_profile=settings.clinic_deploy_profile,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
