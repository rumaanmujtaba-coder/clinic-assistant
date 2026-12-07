"""List every template guard override: two-person (retired) and single-owner (ADR 0018 §8; H03-C9).

    uv run python -m scripts.audit.list_template_overrides [--db NAME] [--format md|json]
    uv run python -m scripts.audit.list_template_overrides --update-doc docs/safety/safety-case.md

Per template version: key, version, state, approval basis, content hash, the guard verdict that
was overridden (always `unsafe`, kept on the version), the deterministic check result and
checker, whether the override is currently valid, and each approver (username, role, time,
written justification), whether each override row is SUPERSEDED (by an audited withdrawal,
ADR 0018 §8.7, with its reason), and for single-owner rows the fixed statement "single owner
approval — no independent second check" (§8.6). The evaluation report (`eval.run`) and the
safety case include this listing. Read-only. Template text and patient data are never printed.
Exit code 0 = listed, 2 = could not read the database.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import psycopg

BEGIN = "<!-- template-guard-overrides:begin -->"
END = "<!-- template-guard-overrides:end -->"

QUERY = """
WITH o AS (
  SELECT id, template_version_id, approver_id, approver_role, created_at, justification,
         content_sha256, 'two_person' AS kind, NULL::text AS independence
    FROM clinic.template_guard_overrides
  UNION ALL
  SELECT id, template_version_id, approver_id, approver_role, created_at, justification,
         content_sha256, 'single_owner', independence
    FROM clinic.template_single_owner_overrides
)
SELECT t.key, tv.version, tv.state, tv.approval_basis, tv.content_sha256, tv.guard_model_id,
       tv.guard_verdict, tv.deterministic_result, tv.deterministic_checker,
       clinic.template_version_effective(tv.id) AS valid,
       u.username, o.approver_role, o.created_at, o.justification, o.content_sha256,
       o.kind, o.independence, u.is_active, s.override_id IS NOT NULL AS superseded,
       w.reason AS withdrawal_reason, w.created_at AS withdrawn_at, wu.username AS withdrawn_by
  FROM o
  JOIN clinic.template_versions tv ON tv.id = o.template_version_id
  JOIN clinic.templates t ON t.id = tv.template_id
  JOIN clinic.users u ON u.id = o.approver_id
  LEFT JOIN clinic.template_override_supersessions s ON s.override_id = o.id
  LEFT JOIN clinic.template_approval_withdrawals w ON w.template_version_id = tv.id
  LEFT JOIN clinic.users wu ON wu.id = w.withdrawn_by
 ORDER BY t.key, tv.version, o.created_at
"""


def list_overrides(conn: psycopg.Connection) -> list[dict]:
    """One entry per template version that has at least one override row."""
    out: dict[tuple[str, int], dict] = {}
    for (key, version, state, basis, sha, gmodel, gverdict, det, checker, valid,
         user, role, at, justification, o_sha, kind, independence, active, superseded,
         w_reason, w_at, w_by) in conn.execute(QUERY).fetchall():  # fmt: skip
        item = out.setdefault(
            (key, version),
            {
                "key": key,
                "version": version,
                "state": state,
                "approval_basis": basis,
                "content_sha256": sha,
                "guard_model_id": gmodel,
                "guard_verdict": gverdict,
                "deterministic_result": det,
                "deterministic_checker": checker,
                "override_valid": bool(valid),
                "withdrawal": (
                    {"by": w_by, "at": w_at.isoformat(timespec="seconds"), "reason": w_reason}
                    if w_at is not None
                    else None
                ),
                "approvers": [],
            },
        )
        item["approvers"].append(
            {
                "username": user,
                "role": role,
                "at": at.isoformat(timespec="seconds"),
                "justification": justification,
                "covers_current_content": o_sha == sha,
                "kind": kind,
                "independence": independence,
                "account_active": bool(active),
                "superseded": bool(superseded),
            }
        )
    return list(out.values())


def collect(db: str | None = None) -> dict:
    """For the eval report: never raises; an unreadable database is reported, not hidden."""
    from services.api.settings import get_settings

    settings = get_settings()
    name = db or settings.clinic_db_name
    try:
        with psycopg.connect(
            **settings.conn_kwargs("superuser", name), autocommit=True, connect_timeout=3
        ) as conn:
            items = list_overrides(conn)
    except Exception as exc:  # noqa: BLE001 - reported, never hidden
        return {"status": "unavailable", "db": name, "error": type(exc).__name__, "items": []}
    return {"status": "listed", "db": name, "items": items}


def _cell(text: str) -> str:
    return re.sub(r"\s+", " ", text).replace("|", "\\|")


def render_md(listing: dict) -> str:
    head = (
        f"Source: `scripts.audit.list_template_overrides`, database `{listing.get('db')}`, "
        f"{listing.get('generated_at') or datetime.now(UTC).isoformat(timespec='seconds')}."
    )
    if listing["status"] != "listed":
        return (
            f"{head}\n\n**Override listing UNAVAILABLE** ({listing['status']}"
            f"{': ' + listing['error'] if listing.get('error') else ''}). "
            "Overrides cannot be confirmed absent."
        )
    if not listing["items"]:
        return f"{head}\n\n**No template guard overrides recorded.**"
    out = [
        head,
        "",
        "| Template | v | State | Basis | Guard verdict (kept) | Deterministic | In effect | "
        "Approver | Role | When | Justification | Override row |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for it in listing["items"]:
        for a in it["approvers"]:
            out.append(
                f"| {it['key']} | {it['version']} | {it['state']} | "
                f"{it['approval_basis'] or '—'} | {it['guard_verdict']} "
                f"(`{(it['guard_model_id'] or '').split('/')[-1]}`) | "
                f"{it['deterministic_result']} | {'yes' if it['override_valid'] else 'no'} | "
                f"{a['username']}{'' if a['account_active'] else ' (deactivated)'} | "
                f"{a['role']} | {a['at']} | {_cell(a['justification'])} | "
                f"{'SUPERSEDED' if a['superseded'] else 'current'}"
                f"{'; ' + a['independence'] if a['independence'] else ''} |"
            )
        if it["withdrawal"]:
            w = it["withdrawal"]
            out.append(
                f"| {it['key']} | {it['version']} | withdrawn | — | — | — | no | {w['by']} | "
                f"withdrawal | {w['at']} | {_cell(w['reason'])} | — |"
            )
    out += ["", summary_line(listing["items"])]
    return "\n".join(out)


_OTHER_STATES = ("withdrawn", "superseded", "draft", "rejected")


def summary_line(items: list[dict]) -> str:
    """Counts by CURRENT state: only `approved` versions are currently approved; a withdrawn or
    superseded version keeps its approval basis on record but is counted under its own state."""
    n = len(items)
    by_state = {
        st: sum(1 for it in items if it["state"] == st) for st in ("approved", *_OTHER_STATES)
    }
    parts = [f"{n} template version{'' if n == 1 else 's'} with overrides",
             f"{by_state['approved']} currently approved"]  # fmt: skip
    parts += [f"{by_state[st]} {st}" for st in _OTHER_STATES if by_state[st]]
    return "; ".join(parts) + "."


def update_doc(path: Path, md: str) -> None:
    text = path.read_text(encoding="utf-8")
    if BEGIN not in text or END not in text:
        raise SystemExit(f"{path}: override listing markers missing")
    pre, rest = text.split(BEGIN, 1)
    _old, post = rest.split(END, 1)
    path.write_text(f"{pre}{BEGIN}\n{md}\n{END}{post}", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=None)
    ap.add_argument("--format", choices=("md", "json"), default="md")
    ap.add_argument("--update-doc", type=Path, default=None)
    args = ap.parse_args(argv)
    listing = collect(args.db)
    listing["generated_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    if args.format == "json":
        print(json.dumps(listing, ensure_ascii=False, indent=2))
    else:
        print(render_md(listing))
    if args.update_doc is not None and listing["status"] == "listed":
        update_doc(args.update_doc, render_md(listing))
    return 0 if listing["status"] == "listed" else 2


if __name__ == "__main__":
    sys.exit(main())
