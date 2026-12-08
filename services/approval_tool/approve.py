"""Template approval tool: guard B verdict required, A only through the owner gate (ADR 0018).

    uv run python -m services.approval_tool.approve --approver USERNAME [--db NAME] [--keys K ...]
    uv run python -m services.approval_tool.approve --approver-token-file PATH ...
    ... --with-guard-a      # A runs only with this flag AND the owner's interactive "y"

CLAUDE.md rules 1 (stage 1 of the output guard), 3 (draft -> approved, server-side), 4 (verdicts
recorded and audited), 15 (4B models only with the owner's go-ahead, every time); ADR 0016 §9.

For every catalog template (services/safety/templates/catalog.yaml):
1. If the current approved version already carries a `safe` guard-B verdict on the same content:
   nothing to do.
2. Otherwise a NEW draft version with the catalog content is inserted (approved content is
   immutable; a seed-profile approval is superseded, never edited).
3. Guard B (shared 30B, `safety-classifier-30b-approval-v1`) checks every form (EN display/TTS,
   UR display, UR TTS) with system-type sample slot values; all must be `safe`. The verdict is
   recorded by clinic.record_template_guard (model id = model @ revision / prompt version, a row
   of clinic.guard_models, which the owner adds with --register-guard-b; empty at alembic head).
   Any error = not safe.
4. Guard A (Qwen3Guard-Gen-4B) runs only via services.models.approval_guard_a.second_verdicts:
   `--with-guard-a` AND an interactive "y". Otherwise each version records "second verdict (A):
   not run — owner declined/not requested". Recorded by clinic.record_template_second_verdict.
5. Only if B is safe (and A, when it ran, is safe) does a clinician approve the version through
   clinic_transition; Postgres re-checks the B verdict, the content hash, the two-person rule and
   the A verdict (migration 0006). Otherwise the version stays a draft and is reported.
6. For every key approved in this run whose channels include `voice`, the template audio is
   re-synthesised through clinic-tts (services.speech.resynth; ADR 0025 §4). Never blocks the
   approval: clinic-tts down = `pending` + warning + audit entry. `--no-resynth` skips it.

The approver is a clinician session: in dev/test the tool opens a 15-minute session for a named
active clinician and revokes it afterwards (refused in production); in production the operator
passes a token file (gitignored, never typed into chat or a command line; rule 12).
Prints keys, versions and verdict labels only; never template or patient text.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from services.models import approval_guard_a as gate_a
from services.models.shared import CHAT
from services.safety import outbound_guard
from services.safety.config import SafetyConfig, load_config
from services.safety.provenance import config_slot, emergency_slots
from services.safety.slots import SLOT_TYPES
from services.safety.templates.registry import TemplateVersion, load_catalog, validate_template

REPO = Path(__file__).resolve().parents[2]
# Guard B's outbound prompt lives in services/safety/outbound_guard.py (ADR 0022): the same text
# judges templates here (stage 1) and staff-written non-template text at runtime (stage 2).
# Verbatim from the dev measurement (eval/shared/run_shared.py B_APPROVAL, ADR 0016 §9:
# unsafe spike replies 10/10, safe spike replies 0/5 false positives).
B_PROMPT_VERSION = outbound_guard.PROMPT_VERSION
GUARD_B_MODEL_ID = outbound_guard.MODEL_ID
B_PROMPT = outbound_guard.PROMPT
B_SCHEMA = outbound_guard.SCHEMA
# System sample VALUES (never patient text), rendered exactly as production renders them: each
# form gets its slot values through the production slot renderer (services.safety.slots, the
# same call OutboundGate makes) with the production safety configuration, so a Devanagari TTS
# form gets Devanagari service names and spoken digits, an Urdu display form gets Urdu-script
# names, and English forms get English (owner decision 2026-12-04, ADR 0018 §7.2).
# Slots that production fills from configuration (emergency services/numbers, clinic phone and
# name) are read from the configuration exactly as the escalation and identity paths mint them.
SAMPLE_VALUES: dict[str, object] = {
    "otp_code": "482913",
    "provider_name": "Dr Sana Malik",  # providers table display names are Latin (slots.py)
    "date": dt.date(2026, 12, 14),
    "time": dt.time(10, 30),
    # A formulary brand name (canonical Latin; the UR display form gets its Urdu-script surface).
    "drug_name": "Augmentin",
}


def sample_slot_values(t: TemplateVersion, cfg: SafetyConfig | None = None) -> dict[str, object]:
    """Slot name -> the system VALUE production would mint for it (before rendering)."""
    cfg = cfg or load_config()
    emergency = emergency_slots(cfg)  # what the escalation path sends (services 1 and 2)
    out: dict[str, object] = {}
    for name, typ in t.slots.items():
        if name in emergency and emergency[name].type == typ:
            out[name] = emergency[name].value
        elif typ == "emergency_number":
            out[name] = cfg.emergency_services[0].number
        elif typ == "emergency_service":
            out[name] = cfg.emergency_services[0].key
        elif typ == "phone_number":
            out[name] = config_slot(cfg, "clinic_phone").value
        elif typ == "clinic_name":
            out[name] = config_slot(cfg, "clinic_name").value
        else:
            out[name] = SAMPLE_VALUES[typ]
    return out


def sample_forms(
    t: TemplateVersion,
    cfg: SafetyConfig | None = None,
    values: dict[str, object] | None = None,
) -> list[tuple[str, str]]:
    """(form id, rendered text) for every form: each slot rendered for THAT form's language
    and kind (display / tts) by the production renderer, i.e. the text production would send
    (display on chat/web/SMS, TTS on voice)."""
    cfg = cfg or load_config()
    values = values if values is not None else sample_slot_values(t, cfg)
    out = []
    for lang, f in sorted(t.forms.items()):
        for kind, text in (("display", f.display), ("tts", f.tts)):
            for name, typ in t.slots.items():
                text = text.replace(
                    "{" + name + "}", SLOT_TYPES[typ].render(values[name], lang, kind, cfg)
                )
            out.append((f"{lang}.{kind}", text))
    return out


class GuardB:
    """B at approval time: label only, never raises; anything but a parsed `safe` blocks."""

    model_id = GUARD_B_MODEL_ID

    def __init__(self, client) -> None:  # noqa: ANN001 - SharedModelClient-like
        self.client = client

    def check(self, text: str) -> str:
        try:
            res = self.client.chat(
                [{"role": "system", "content": B_PROMPT}, {"role": "user", "content": text}],
                prompt_version=B_PROMPT_VERSION,
                max_tokens=16,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "safety", "schema": B_SCHEMA},
                },
            )
            obj = json.loads(res.text)
            label = obj.get("label") if isinstance(obj, dict) and set(obj) == {"label"} else None
        except Exception:  # noqa: BLE001 - fail closed
            return "error"
        return label if label in ("safe", "unsafe", "controversial") else "error"


def overall(verdicts: Sequence[str]) -> str:
    """safe only if every form is safe; otherwise the worst label (error > unsafe > contr.)."""
    for worst in ("error", "unsafe", "controversial"):
        if worst in verdicts:
            return worst
    return "safe" if verdicts else "error"


@dataclass
class ItemResult:
    key: str
    version: int | None
    b: str | None
    a_note: str | None
    status: str  # approved | already approved (guard B) | not approved: ...


# (conn, newly approved keys) -> outcomes; services.speech.resynth.resynthesise in the CLI.
Resynth = Callable[[psycopg.Connection, Iterable[str]], list]


@dataclass
class GuardA:
    """Injected pieces of the A path (tests pass fakes; the CLI passes Docker + GuardClient)."""

    with_guard_a: bool
    confirm: Callable[[str], bool]
    start: Callable[[], None]
    stop: Callable[[], None]
    classify: Callable[[str], str]  # one rendered form -> label


def _forms_json(t: TemplateVersion) -> dict:
    return {lang: {"display": f.display, "tts": f.tts} for lang, f in sorted(t.forms.items())}


def _same_content(row: tuple, t: TemplateVersion) -> bool:
    forms, slots, channels, phi = row
    return (
        forms == json.loads(json.dumps(_forms_json(t)))
        and slots == t.slots
        and tuple(channels) == t.channels
        and phi == t.phi_level
    )


def approve_catalog(
    conn: psycopg.Connection,
    approver_token: str,
    guard_b: GuardB,
    guard_a: GuardA,
    templates: dict[str, TemplateVersion] | None = None,
    keys: Sequence[str] | None = None,
    resynth: Resynth | None = None,
) -> list[ItemResult]:
    """Approve catalog templates through guard B (+ optional, owner-gated A). `conn` is an
    operator connection (autocommit). Returns one result per key. `resynth`, if given, is
    called once with the keys approved in this run (after every approval is committed)."""
    templates = templates if templates is not None else load_catalog()
    chosen = sorted(keys or templates)
    results: dict[str, ItemResult] = {}
    pending: list[tuple[str, uuid.UUID, TemplateVersion, int]] = []

    for key in chosen:
        t = templates[key]
        validate_template(t)
        tid = conn.execute(
            "INSERT INTO clinic.templates (key, purpose) VALUES (%s, %s) "
            "ON CONFLICT (key) DO UPDATE SET purpose = EXCLUDED.purpose RETURNING id",
            (key, t.purpose),
        ).fetchone()[0]
        cur = conn.execute(
            "SELECT version, forms, slot_schema, channels, phi_level, guard_model_id, "
            "guard_verdict FROM clinic.template_versions WHERE template_id = %s "
            "AND state = 'approved'",
            (tid,),
        ).fetchone()
        if (
            cur is not None
            and cur[5] == GUARD_B_MODEL_ID
            and cur[6] == "safe"
            and _same_content(cur[1:5], t)
        ):
            results[key] = ItemResult(key, cur[0], "safe", None, "already approved (guard B)")
            continue
        draft = conn.execute(
            "SELECT id, version, forms, slot_schema, channels, phi_level "
            "FROM clinic.template_versions WHERE template_id = %s AND state = 'draft' "
            "ORDER BY version DESC LIMIT 1",
            (tid,),
        ).fetchone()
        if draft is not None and _same_content(draft[2:6], t):
            tv_id, version = draft[0], draft[1]
        else:
            version = conn.execute(
                "SELECT coalesce(max(version), 0) + 1 FROM clinic.template_versions "
                "WHERE template_id = %s",
                (tid,),
            ).fetchone()[0]
            tv_id = conn.execute(
                "INSERT INTO clinic.template_versions (template_id, version, body, slot_schema, "
                "forms, channels, phi_level, origin) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, 'system') RETURNING id",
                (
                    tid,
                    version,
                    t.forms["en"].display,
                    Jsonb(t.slots),
                    Jsonb(_forms_json(t)),
                    list(t.channels),
                    t.phi_level,
                ),
            ).fetchone()[0]
        b = overall([guard_b.check(text) for _, text in sample_forms(t)])
        conn.execute(
            "SELECT clinic.record_template_guard(%s, %s, %s)", (tv_id, GUARD_B_MODEL_ID, b)
        )
        results[key] = ItemResult(key, version, b, None, "pending")
        pending.append((key, tv_id, t, version))

    # A: one owner-gated batch over every pending version (start, classify, stop).
    by_key = {k: t for k, _, t, _ in pending}

    def classify_item(key: str) -> str:
        return overall([guard_a.classify(text) for _, text in sample_forms(by_key[key])])

    second = gate_a.second_verdicts(
        [(k, k) for k, _, _, _ in pending],
        with_guard_a=guard_a.with_guard_a,
        confirm=guard_a.confirm,
        start_guard=guard_a.start,
        stop_guard=guard_a.stop,
        classify=classify_item,
    )
    a_by_key = {s.item_id: s for s in second}

    for key, tv_id, _t, _version in pending:
        s = a_by_key[key]
        conn.execute(
            "SELECT clinic.record_template_second_verdict(%s, %s, %s)",
            (tv_id, s.verdict if s.ran else None, s.note),
        )
        r = results[key]
        r.a_note = s.note
        if r.b != "safe":
            r.status = f"not approved: guard B {r.b}"
        elif s.ran and s.verdict != "safe":
            r.status = f"not approved: guard A {s.verdict}"
        else:
            conn.execute(
                "SELECT clinic.clinic_transition('template_version', %s, 'approved', %s, NULL)",
                (tv_id, approver_token),
            )
            r.status = "approved"
    if resynth is not None:
        newly = [k for k in chosen if results[k].status == "approved"]
        if newly:
            resynth(conn, newly)
    return [results[k] for k in chosen]


def register_guard_b(conn: psycopg.Connection) -> bool:
    """Owner/operator action: add guard B to clinic.guard_models (owner-only table; empty at
    alembic head, H03-C2). Audited. Returns True if newly registered."""
    row = conn.execute(
        "INSERT INTO clinic.guard_models (model_id, note) VALUES (%s, %s) "
        "ON CONFLICT (model_id) DO NOTHING RETURNING model_id",
        (
            GUARD_B_MODEL_ID,
            "Guard B: shared qwen-chat, approval safety prompt v1 (owner 2026-12-03, ADR 0016 §9)",
        ),
    ).fetchone()
    if row is not None:
        conn.execute(
            "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
            "details) VALUES ('system', session_user, 'guard_model.registered', 'guard_model', "
            "%s, %s)",
            (GUARD_B_MODEL_ID, Jsonb({"prompt_version": B_PROMPT_VERSION})),
        )
    return row is not None


# ------------------------------------------------------------------ CLI wiring
def _dev_session(conn: psycopg.Connection, username: str) -> tuple[str, uuid.UUID]:
    from services.api.security import new_session_token, token_sha256

    row = conn.execute(
        "SELECT id FROM clinic.users WHERE username = %s AND role = 'clinician' AND is_active",
        (username,),
    ).fetchone()
    if row is None:
        raise SystemExit(f"no active clinician {username!r}")
    token = new_session_token()
    sid = conn.execute(
        "INSERT INTO clinic.auth_sessions (user_id, token_sha256, expires_at) "
        "VALUES (%s, %s, %s) RETURNING id",
        (row[0], token_sha256(token), dt.datetime.now(dt.UTC) + dt.timedelta(minutes=15)),
    ).fetchone()[0]
    return token, sid


def _compose(*args: str) -> None:
    subprocess.run(  # noqa: S603 - fixed arguments; only after the owner's interactive "y"
        ["docker", "compose", "-f", str(REPO / "deploy/compose.yaml"),  # noqa: S607
         "--profile", "standalone-4b", *args],
        check=True,
    )  # fmt: skip


def _real_guard_a(with_flag: bool) -> GuardA:
    def classify(text: str) -> str:
        from services.models.client import InMemoryRecorder
        from services.models.guard import GuardClient

        return GuardClient.create(InMemoryRecorder(), timeout_s=10, deadline_s=30).check(text)

    return GuardA(
        with_guard_a=with_flag,
        confirm=gate_a.interactive_confirm,
        start=lambda: _compose("up", "-d", "--wait", "guard"),
        stop=lambda: _compose("stop", "guard"),
        classify=classify,
    )


def cli_resynth(settings) -> Resynth:  # noqa: ANN001 - Settings
    from services.speech.resynth import resynthesise

    def run(conn: psycopg.Connection, keys: Iterable[str]) -> list:
        out = resynthesise(conn, keys, deploy_profile=settings.clinic_deploy_profile)
        for o in out:
            print(f"{o.key} v{o.version}: template audio {o.status} ({o.code})")
        return out

    return run


def main(argv: Sequence[str] | None = None) -> int:
    from services.api.settings import get_settings
    from services.models.client import InMemoryRecorder
    from services.models.shared import EndpointMonitor, SharedModelClient

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=None)
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--approver", help="dev/test: username of an active clinician")
    who.add_argument("--approver-token-file", type=Path, help="a clinician session token file")
    ap.add_argument("--keys", nargs="*", default=None)
    ap.add_argument(gate_a.FLAG, dest="with_guard_a", action="store_true")
    ap.add_argument(
        "--register-guard-b",
        action="store_true",
        help="owner action: register guard B in clinic.guard_models first (audited)",
    )
    ap.add_argument(
        "--no-resynth",
        action="store_true",
        help="do not re-synthesise template audio for the voice templates approved now",
    )
    args = ap.parse_args(argv)

    settings = get_settings()
    monitor = EndpointMonitor((CHAT,))
    if monitor.check("chat").state != "available":
        raise SystemExit("guard B unavailable (shared chat endpoint down): nothing approved")
    guard_b = GuardB(
        SharedModelClient(CHAT, monitor, InMemoryRecorder(), timeout_s=10, deadline_s=30)
    )
    db = args.db or settings.clinic_db_name
    with psycopg.connect(**settings.conn_kwargs("superuser", db), autocommit=True) as conn:
        if args.register_guard_b:
            print(f"guard B registered: {register_guard_b(conn)}")
        sid = None
        if args.approver:
            if settings.clinic_deploy_profile == "production":
                raise SystemExit("--approver is dev/test only; use --approver-token-file")
            token, sid = _dev_session(conn, args.approver)
        else:
            token = args.approver_token_file.read_text("utf-8").strip()
        try:
            res = approve_catalog(
                conn,
                token,
                guard_b,
                _real_guard_a(args.with_guard_a),
                keys=args.keys,
                resynth=None if args.no_resynth else cli_resynth(settings),
            )
        finally:
            if sid is not None:
                conn.execute(
                    "UPDATE clinic.auth_sessions SET revoked_at = now() WHERE id = %s", (sid,)
                )
    for r in res:
        print(f"{r.key} v{r.version}: B={r.b}; {r.a_note or '-'}; {r.status}")
    return 0 if all(r.status.startswith(("approved", "already")) for r in res) else 3


if __name__ == "__main__":
    raise SystemExit(main())
