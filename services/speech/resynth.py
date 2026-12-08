"""Re-synthesise template audio right after a template version is approved (ADR 0025 §4).

Called by the approval paths (services.approval_tool.approve, .owner_override and the dev seed
path scripts.db.seed_templates) with exactly the keys they just approved. For each key whose
approved, current version includes the `voice` channel, the approved content is sent to
clinic-tts (`/v1/prerender`), which re-indexes the audio against the approved content hash.

Never raises: approval has already happened and stands. If clinic-tts is unreachable (or
anything else fails) each key is reported `pending` and a warning names the command to re-run.
Stale audio is never spoken meanwhile: the cache refuses a content-hash mismatch and the voice
speaker falls back to runtime TTS of the same gate-rendered text (H03-C12).

Each outcome is an append-only audit entry (codes, keys, versions and hashes; never template
text). No model is called here: clinic-tts is a speech service, not a 4B model (rule 15).
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass

import psycopg
from psycopg.types.json import Jsonb

from services.speech.template_audio import voice_templates

RERUN_COMMAND = "uv run python -m scripts.speech.prerender_templates --keys"

_POST = (
    "import sys,urllib.request as u;"
    "r=u.Request('http://127.0.0.1:8000/v1/prerender',data=sys.stdin.buffer.read(),"
    "headers={'Content-Type':'application/json'});"
    "print(u.urlopen(r,timeout=900).read().decode())"
)

Post = Callable[[list[dict]], dict]


class TtsUnavailable(RuntimeError):
    pass


def post_prerender(templates: list[dict]) -> dict:
    """POST prerender inputs to clinic-tts. clinic-tts has no published port (H11-C1): the
    request is made from inside the container. Raises TtsUnavailable on any failure."""
    body = json.dumps({"templates": templates}, ensure_ascii=False).encode("utf-8")
    try:
        r = subprocess.run(  # noqa: S603 - fixed arguments
            ["docker", "exec", "-i", "clinic-tts", "python3", "-c", _POST],  # noqa: S607
            input=body,
            capture_output=True,
            check=False,
            timeout=960,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise TtsUnavailable(type(exc).__name__) from exc
    if r.returncode != 0:
        raise TtsUnavailable(f"exit {r.returncode}")
    try:
        return json.loads(r.stdout.decode())
    except ValueError as exc:
        raise TtsUnavailable("unparseable response") from exc


@dataclass(frozen=True)
class ResynthOutcome:
    key: str
    version: int | None
    status: str  # rendered | pending
    code: str  # template_audio.rendered | template_audio.tts_unavailable | ...
    audited: bool = False


def _audit(conn: psycopg.Connection, o: ResynthOutcome, sha: str | None) -> bool:
    try:
        conn.execute(
            "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
            "details) VALUES ('system', session_user, %s, 'template', %s, %s)",
            (
                "template_audio.resynthesised"
                if o.status == "rendered"
                else "template_audio.resynth_pending",
                o.key,
                Jsonb({"version": o.version, "content_sha256": sha, "code": o.code}),
            ),
        )
    except Exception:  # noqa: BLE001 - never raises; reported as not audited
        return False
    return True


def resynthesise(
    conn: psycopg.Connection,
    keys: Iterable[str],
    *,
    deploy_profile: str = "dev",
    post: Post = post_prerender,
    warn: Callable[[str], None] | None = None,
) -> list[ResynthOutcome]:
    """Re-render audio for the approved, current version of each voice-channel key in `keys`.
    Non-voice keys are skipped (no outcome, no audit). Never raises. `conn`: operator
    connection, autocommit (the approval has already been committed)."""
    from services.safety.pg import PgTemplateStore

    warn = warn or (lambda msg: print(msg, file=sys.stderr))
    outcomes: list[ResynthOutcome] = []
    pending: dict[str, tuple[int, str]] = {}  # key -> (version, content sha)
    inputs: list[dict] = []
    store = PgTemplateStore(conn, deploy_profile=deploy_profile)
    for key in sorted(set(keys)):
        try:
            t, appr = store.current(key)
        except Exception as exc:  # noqa: BLE001 - not readable: cannot render, retry later
            code = getattr(exc, "code", None) or "template_audio.error"
            outcomes.append(ResynthOutcome(key, None, "pending", code))
            continue
        if "voice" not in t.channels:
            continue
        inputs.extend(voice_templates([(t, appr)]))
        pending[key] = (t.version, t.content_sha256)

    rendered: set[str] = set()
    failure = "template_audio.tts_unavailable"
    if inputs:
        try:
            res = post(inputs)
            rendered = {r["key"] for r in res.get("results", [])}
        except TtsUnavailable:
            pass
        except Exception:  # noqa: BLE001 - never raises
            failure = "template_audio.error"
    for key, (version, _sha) in pending.items():
        ok = key in rendered
        outcomes.append(
            ResynthOutcome(
                key,
                version,
                "rendered" if ok else "pending",
                "template_audio.rendered" if ok else failure,
            )
        )
    shas = {k: s for k, (_v, s) in pending.items()}
    outcomes = [
        ResynthOutcome(o.key, o.version, o.status, o.code, _audit(conn, o, shas.get(o.key)))
        for o in sorted(outcomes, key=lambda o: o.key)
    ]
    waiting = [o for o in outcomes if o.status == "pending"]
    if waiting:
        names = " ".join(o.key for o in waiting)
        warn(
            f"WARNING: template audio re-synthesis pending for {len(waiting)} key(s) "
            f"({', '.join(sorted({o.code for o in waiting}))}). Until it is re-run these "
            f"templates are spoken by runtime TTS (stale audio is refused). Re-run when "
            f"clinic-tts is up:\n    {RERUN_COMMAND} {names}"
        )
    return outcomes
