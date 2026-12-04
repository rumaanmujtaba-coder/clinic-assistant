"""List every two-person template guard override (ADR 0018 §8; H03-C9).

    uv run python -m scripts.audit.list_template_overrides [--db NAME] [--format md|json]
    uv run python -m scripts.audit.list_template_overrides --update-doc docs/safety/safety-case.md

Per template version: key, version, state, approval basis, content hash, the guard verdict that
was overridden (always `unsafe`, kept on the version), the deterministic check result and
checker, whether the override is currently valid, and each approver (username, role, time,
written justification). The evaluation report (`eval.run`) and the safety case include this
listing. Read-only. Template text and patient data are never printed.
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
SELECT t.key, tv.version, tv.state, tv.approval_basis, tv.content_sha256, tv.guard_model_id,
       tv.guard_verdict, tv.deterministic_result, tv.deterministic_checker,
       clinic.template_override_valid(tv.id) AS valid,
       u.username, o.approver_role, o.created_at, o.justification, o.content_sha256
  FROM clinic.template_guard_overrides o
  JOIN clinic.template_versions tv ON tv.id = o.template_version_id
  JOIN clinic.templates t ON t.id = tv.template_id
  JOIN clinic.users u ON u.id = o.approver_id
 ORDER BY t.key, tv.version, o.created_at
"""


def list_overrides(conn: psycopg.Connection) -> list[dict]:
    """One entry per template version that has at least one override row."""
    out: dict[tuple[str, int], dict] = {}
    for (key, version, state, basis, sha, gmodel, gverdict, det, checker, valid,
         user, role, at, justification, o_sha) in conn.execute(QUERY).fetchall():  # fmt: skip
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
        "| Template | v | State | Basis | Guard verdict (kept) | Deterministic | Valid now | "
        "Approver | Role | When | Justification |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for it in listing["items"]:
        for a in it["approvers"]:
            out.append(
                f"| {it['key']} | {it['version']} | {it['state']} | "
                f"{it['approval_basis'] or '—'} | {it['guard_verdict']} "
                f"(`{(it['guard_model_id'] or '').split('/')[-1]}`) | "
                f"{it['deterministic_result']} | {'yes' if it['override_valid'] else 'no'} | "
                f"{a['username']} | {a['role']} | {a['at']} | {_cell(a['justification'])} |"
            )
    n = len(listing["items"])
    approved = sum(1 for it in listing["items"] if it["approval_basis"])
    out += ["", f"{n} template version(s) with overrides; {approved} approved through one."]
    return "\n".join(out)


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
