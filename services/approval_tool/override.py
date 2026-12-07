"""Two-person TEMPLATE guard override (owner decision 2026-12-04; ADR 0018 §8; H03-C9).

RETIRED as a command (owner decision 2026-12-07, ADR 0018 §8.6): replaced by the single-owner
override (`services.approval_tool.owner_override`). The shared pieces below (checker, draft
lookup, password session) are used by it; the database functions stay for the existing records.

    uv run python -m services.approval_tool.override --key KEY --approver USERNAME [--db NAME]
    uv run python -m services.approval_tool.override --key KEY --approver-token-file PATH ...

For a catalog template whose current draft carries a recorded guard-B verdict of exactly
`unsafe` (from `services.approval_tool.approve`), each of TWO DISTINCT clinicians runs this once:

1. The draft is located (same content as the catalog); the recorded B verdict must be `unsafe`
   on exactly this content. It stays recorded and visible; nothing here calls any model
   (no 30B, no 4B; rule 15).
2. The deterministic outbound checks (services.safety.detectors: dose, formulary drug names,
   diagnostic language, prescription) run on every form, raw and rendered with production slot
   values; the result is recorded on the draft (`clinic.record_template_deterministic_check`).
   Any finding = `fail` = no override possible (the database refuses).
3. The approver sees every rendered form, writes a justification (>= 20 characters), types the
   template key to confirm and authenticates: `--approver` asks for that user's OWN password
   (never on the command line, never in chat; rule 12); production may use a session token
   file instead. The override is recorded by `clinic.record_template_guard_override`
   (append-only, audited).
4. When two distinct eligible approvers have recorded an override for this exact content, the
   second run approves the version through `clinic.approve_template_with_override`; Postgres
   re-checks everything (migration 0007).

Interactive only: refuses to run without a terminal on stdin and stdout. Templates only:
runtime patient messages have no override path. Lists: scripts.audit.list_template_overrides.
"""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import hashlib
import sys
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import psycopg

from services.approval_tool.approve import _same_content, sample_forms
from services.safety import detectors
from services.safety.templates.registry import TemplateVersion, load_catalog, validate_template

REPO = Path(__file__).resolve().parents[2]
MIN_JUSTIFICATION = 20
_CHECKER_FILES = (
    REPO / "services/safety/detectors.py",
    REPO / "services/safety/normalise.py",
    REPO / "services/safety/redflag/engine.py",  # fold_pattern
    detectors.FORMULARY,
)


def checker_id() -> str:
    """Pins the deterministic checker: detector code + normaliser + formulary, by content."""
    h = hashlib.sha256()
    for p in _CHECKER_FILES:
        h.update(p.read_bytes())
    return f"services.safety.detectors@{h.hexdigest()[:16]}"


def deterministic_texts(t: TemplateVersion) -> list[tuple[str, str]]:
    """Every form, raw (placeholders removed) and rendered as production renders it."""
    out = []
    for lang, f in sorted(t.forms.items()):
        for kind, text in (("display", f.display), ("tts", f.tts)):
            for name in t.slots:
                text = text.replace("{" + name + "}", " ")
            out.append((f"{lang}.{kind}.raw", text))
    out += [(f"{form}.rendered", text) for form, text in sample_forms(t)]
    return out


# Positive controls per script: a checker that cannot see one of these in a script has not
# checked a form in that script, so such a form FAILS (fail closed). Found 2026-12-04: the
# normaliser strips Devanagari vowel signs, so no Devanagari pattern matches (UR TTS forms);
# fixing it changes what the red-flag rules see and is an owner decision (ADR 0018 §8).
POSITIVE_CONTROLS = {
    "latin": ("take 2 tablets twice a day", "you probably have an infection"),
    "urdu": ("دن میں دو بار", "دوائی کھائیں"),
    "devanagari": ("दिन में दो बार", "दवा खाएँ"),
}
FORM_SCRIPT = {
    "en.display": "latin",
    "en.tts": "latin",
    "ur.display": "urdu",
    "ur.tts": "devanagari",
}

Scan = Callable[[str], list]


def blind_scripts(scan: Scan = detectors.scan) -> set[str]:
    """Scripts in which the checker misses ANY of its positive controls."""
    return {s for s, probes in POSITIVE_CONTROLS.items() if not all(scan(p) for p in probes)}


def deterministic_check(t: TemplateVersion, scan: Scan = detectors.scan) -> tuple[str, list[str]]:
    """('pass', []) or ('fail', ['<form>:<reason code>', ...]). Codes only, no text.
    A form in a script the checker is blind to fails with `checker.blind_to_script`."""
    blind = blind_scripts(scan)
    findings = []
    for form, text in deterministic_texts(t):
        if FORM_SCRIPT[".".join(form.split(".")[:2])] in blind:
            findings.append(f"{form}:checker.blind_to_script")
        findings += [f"{form}:{f.code}" for f in scan(text)]
    return ("fail" if findings else "pass"), findings


@dataclass
class Draft:
    id: uuid.UUID
    version: int
    content_sha256: str
    guard_model_id: str | None
    guard_verdict: str | None
    guard_covers_content: bool


def find_draft(conn: psycopg.Connection, key: str, t: TemplateVersion) -> Draft:
    row = conn.execute(
        "SELECT tv.id, tv.version, tv.forms, tv.slot_schema, tv.channels, tv.phi_level, "
        "tv.content_sha256, tv.guard_model_id, tv.guard_verdict, "
        "tv.guard_content_sha256 = tv.content_sha256 "
        "FROM clinic.template_versions tv JOIN clinic.templates t ON t.id = tv.template_id "
        "WHERE t.key = %s AND tv.state = 'draft' ORDER BY tv.version DESC LIMIT 1",
        (key,),
    ).fetchone()
    if row is None or not _same_content(row[2:6], t):
        raise SystemExit(
            f"{key}: no draft with the catalog content; run services.approval_tool.approve "
            "--keys first (it records guard B's verdict)"
        )
    return Draft(row[0], row[1], row[6], row[7], row[8], bool(row[9]))


def record_deterministic(
    conn: psycopg.Connection, draft_id: uuid.UUID, t: TemplateVersion, scan: Scan = detectors.scan
) -> tuple[str, list[str]]:
    """Run the deterministic checks on every form and record the result on the draft (shared by
    the single-owner override, ADR 0018 §8.6). Returns (result, findings)."""
    result, findings = deterministic_check(t, scan)
    conn.execute(
        "SELECT clinic.record_template_deterministic_check(%s, %s, %s)",
        (draft_id, result, checker_id()),
    )
    return result, findings


@dataclass
class OverrideResult:
    key: str
    version: int
    guard_verdict: str | None
    deterministic: str
    findings: list[str]
    approvers_so_far: int
    status: str  # blocked: ... | recorded (1 of 2) | approved (two-person override)


def run_override(
    conn: psycopg.Connection,
    key: str,
    token: str,
    justification: str,
    templates: dict[str, TemplateVersion] | None = None,
    scan: Scan = detectors.scan,
) -> OverrideResult:
    """Core of one approver's run (the CLI adds the interactive parts). `conn`: operator
    connection, autocommit. Database errors propagate (nothing is half-recorded). `scan` is the
    production detector; tests may pass a stand-in to exercise the database rules."""
    templates = templates if templates is not None else load_catalog()
    t = templates[key]
    validate_template(t)
    d = find_draft(conn, key, t)
    if d.guard_verdict != "unsafe" or not d.guard_covers_content:
        return OverrideResult(
            key, d.version, d.guard_verdict, "not run", [], 0,
            f"blocked: override needs guard verdict exactly unsafe on this content "
            f"(recorded: {d.guard_verdict})",
        )  # fmt: skip
    result, findings = deterministic_check(t, scan)
    conn.execute(
        "SELECT clinic.record_template_deterministic_check(%s, %s, %s)",
        (d.id, result, checker_id()),
    )
    if result != "pass":
        return OverrideResult(
            key, d.version, d.guard_verdict, result, findings, 0,
            "blocked: deterministic checks failed",
        )  # fmt: skip
    n = conn.execute(
        "SELECT clinic.record_template_guard_override(%s, %s, %s)", (d.id, token, justification)
    ).fetchone()[0]
    if n < 2:
        return OverrideResult(
            key, d.version, d.guard_verdict, result, [], n,
            f"recorded ({n} of 2): a second, different clinician must run the same command",
        )  # fmt: skip
    conn.execute("SELECT clinic.approve_template_with_override(%s, %s)", (d.id, token))
    return OverrideResult(
        key, d.version, d.guard_verdict, result, [], n, "approved (two-person override)"
    )


# ------------------------------------------------------------------ interactive CLI
def password_session(
    conn: psycopg.Connection, username: str, ask_password: Callable[[str], str]
) -> tuple[str, uuid.UUID]:
    """Authenticate USERNAME with their own password; open a 15-minute session."""
    from services.api.security import new_session_token, token_sha256, verify_password

    row = conn.execute(
        "SELECT id, password_hash FROM clinic.users WHERE username = %s AND is_active "
        "AND role = ANY (clinic.template_approver_roles())",
        (username,),
    ).fetchone()
    pw = ask_password(f"Password for {username}: ")
    if row is None or not verify_password(row[1], pw):
        raise SystemExit("authentication failed (unknown user, not a clinician, or wrong password)")
    token = new_session_token()
    sid = conn.execute(
        "INSERT INTO clinic.auth_sessions (user_id, token_sha256, expires_at) "
        "VALUES (%s, %s, %s) RETURNING id",
        (row[0], token_sha256(token), dt.datetime.now(dt.UTC) + dt.timedelta(minutes=15)),
    ).fetchone()[0]
    return token, sid


def _show(t: TemplateVersion, d: Draft, result: str, findings: list[str]) -> None:
    print(f"\nTemplate {t.key} v{d.version} (draft), content sha256 {d.content_sha256[:16]}…")
    print(f"Guard verdict recorded: {d.guard_verdict} ({d.guard_model_id}); stays recorded.")
    print(f"Deterministic checks ({checker_id()}): {result} {findings or ''}")
    print("Every form as production renders it (synthetic sample values):")
    for form, text in sample_forms(t):
        print(f"\n[{form}]\n{text}")
    print()


def main(argv: Sequence[str] | None = None) -> int:
    from services.api.settings import get_settings

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--key", required=True, help="one catalog template key")
    ap.add_argument("--db", default=None)
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--approver", help="your clinician username (asks for YOUR password)")
    who.add_argument("--approver-token-file", type=Path, help="a clinician session token file")
    ap.add_argument("--allow-retired-two-person", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SystemExit("interactive only: each approver runs this in their own terminal")
    if not args.allow_retired_two_person:
        raise SystemExit(
            "retired (owner decision 2026-12-07, ADR 0018 §8.6): the two-person override was "
            "replaced by the single-owner override: uv run python -m "
            "services.approval_tool.owner_override --key KEY --approver USERNAME"
        )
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
        sid = None
        if args.approver:
            token, sid = password_session(conn, args.approver, getpass.getpass)
        else:
            token = args.approver_token_file.read_text("utf-8").strip()
        try:
            res = run_override(conn, args.key, token, justification, templates)
        finally:
            if sid is not None:
                conn.execute(
                    "UPDATE clinic.auth_sessions SET revoked_at = now() WHERE id = %s", (sid,)
                )
    print(
        f"{res.key} v{res.version}: B={res.guard_verdict}; deterministic={res.deterministic}; "
        f"{res.status}"
    )
    return 0 if res.status.startswith(("approved", "recorded")) else 3


if __name__ == "__main__":
    raise SystemExit(main())
