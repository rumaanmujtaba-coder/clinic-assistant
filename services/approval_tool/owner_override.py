"""Single-owner TEMPLATE guard override (owner decision 2026-12-07; ADR 0018 §8.6; H03-C9).

    uv run python -m services.approval_tool.owner_override --key KEY --approver USERNAME [--db NAME]

Replaces the two-person override (services.approval_tool.override, retired). Solo project: no
independent second reviewer is available and guard A is not used, so ONE approver with a
template-approving role (clinician) approves, and every record states
"single owner approval — no independent second check".

For a catalog template whose current draft carries guard B's recorded verdict of exactly `unsafe`
(from `services.approval_tool.approve --keys KEY`):

1. The deterministic outbound checks (dose, formulary drug names, diagnostic language,
   prescription) run on every form, raw and rendered with production slot values, and are
   recorded on the draft. Any finding, or a script the checker cannot read, = `fail` = refused.
2. The approver sees every rendered form, the kept B verdict and the statement above, writes a
   justification (>= 20 characters), types the template key to confirm and enters THEIR OWN
   password (never on the command line or in chat; rule 12).
3. `clinic.approve_template_single_owner` re-checks everything in Postgres (migration 0008) and
   approves; B's `unsafe` stays on the version.
4. If the template has the `voice` channel its audio is re-synthesised through clinic-tts
   (services.speech.resynth; never blocks: clinic-tts down = `pending` + warning + audit).

Interactive only. Templates only; runtime patient messages have no override path. No model is
called (no 30B, no 4B; rule 15). Listing: scripts.audit.list_template_overrides.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

import psycopg

from services.approval_tool.override import (
    MIN_JUSTIFICATION,
    Scan,
    _show,
    deterministic_check,
    find_draft,
    password_session,
    record_deterministic,
)
from services.safety import detectors
from services.safety.templates.registry import (
    INDEPENDENCE_STATEMENT,
    TemplateVersion,
    load_catalog,
    validate_template,
)


@dataclass
class OwnerOverrideResult:
    key: str
    version: int
    guard_verdict: str | None
    deterministic: str
    findings: list[str]
    status: str  # blocked: ... | approved (single owner override)


def run_single_owner(
    conn: psycopg.Connection,
    key: str,
    token: str,
    justification: str,
    templates: dict[str, TemplateVersion] | None = None,
    scan: Scan = detectors.scan,
    resynth: Callable[[psycopg.Connection, Iterable[str]], list] | None = None,
) -> OwnerOverrideResult:
    """Core of the owner's run (the CLI adds the interactive parts). `conn`: operator connection,
    autocommit. Database errors propagate. `scan` may be a stand-in in tests."""
    templates = templates if templates is not None else load_catalog()
    t = templates[key]
    validate_template(t)
    d = find_draft(conn, key, t)
    if d.guard_verdict != "unsafe" or not d.guard_covers_content:
        return OwnerOverrideResult(
            key, d.version, d.guard_verdict, "not run", [],
            f"blocked: override needs guard verdict exactly unsafe on this content "
            f"(recorded: {d.guard_verdict})",
        )  # fmt: skip
    result, findings = record_deterministic(conn, d.id, t, scan)
    if result != "pass":
        return OwnerOverrideResult(
            key, d.version, d.guard_verdict, result, findings,
            "blocked: deterministic checks failed",
        )  # fmt: skip
    conn.execute(
        "SELECT clinic.approve_template_single_owner(%s, %s, %s)", (d.id, token, justification)
    )
    if resynth is not None:
        resynth(conn, [key])
    return OwnerOverrideResult(
        key, d.version, d.guard_verdict, result, [],
        f"approved (single owner override; {INDEPENDENCE_STATEMENT})",
    )  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    from services.api.settings import get_settings
    from services.approval_tool.approve import cli_resynth

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--key", required=True, help="one catalog template key")
    ap.add_argument("--approver", required=True, help="your clinician username (YOUR password)")
    ap.add_argument("--db", default=None)
    args = ap.parse_args(argv)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SystemExit("interactive only: the owner runs this in their own terminal")
    templates = load_catalog()
    if args.key not in templates:
        raise SystemExit(f"unknown template key {args.key!r}")
    t = templates[args.key]
    settings = get_settings()
    db = args.db or settings.clinic_db_name
    with psycopg.connect(**settings.conn_kwargs("superuser", db), autocommit=True) as conn:
        d = find_draft(conn, args.key, t)
        result, findings = deterministic_check(t)
        _show(t, d, result, findings)
        print(f"This approval will be recorded as: {INDEPENDENCE_STATEMENT}.\n")
        if d.guard_verdict != "unsafe" or result != "pass":
            print("Override not possible: needs guard verdict `unsafe` and deterministic `pass`.")
            return 3
        justification = input(
            f"Your written justification (at least {MIN_JUSTIFICATION} characters):\n> "
        ).strip()
        if len(justification) < MIN_JUSTIFICATION:
            raise SystemExit("justification too short: nothing recorded")
        if input(f"Type the template key to confirm ({args.key}): ").strip() != args.key:
            raise SystemExit("not confirmed: nothing recorded")
        token, sid = password_session(conn, args.approver, getpass.getpass)
        try:
            res = run_single_owner(
                conn, args.key, token, justification, templates, resynth=cli_resynth(settings)
            )
        finally:
            conn.execute("UPDATE clinic.auth_sessions SET revoked_at = now() WHERE id = %s", (sid,))
    print(
        f"{res.key} v{res.version}: B={res.guard_verdict}; deterministic={res.deterministic}; "
        f"{res.status}"
    )
    return 0 if res.status.startswith("approved") else 3


if __name__ == "__main__":
    raise SystemExit(main())
