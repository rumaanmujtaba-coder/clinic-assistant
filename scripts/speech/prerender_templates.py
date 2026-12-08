"""Pre-synthesise audio for every approved voice template (ADR 0025 §4). Operator command.

Reads the APPROVED, CURRENT version of every template from the database (PgTemplateStore, the
same store the outbound gate uses) and sends their TTS forms (EN + UR) to clinic-tts, which
synthesises missing static segments and re-indexes each template against its content hash.
Run after every approval (a changed template is otherwise refused at runtime with 409 and
falls back to full runtime TTS of the gate-rendered text):

    uv run python -m scripts.speech.prerender_templates            # DB (default)
    uv run python -m scripts.speech.prerender_templates --catalog  # dev: seed-approved catalog
    uv run python -m scripts.speech.prerender_templates --keys K ...  # only these keys

The approval tools call services.speech.resynth.resynthesise automatically for the keys they
approve; this command is the manual re-run when that reported `pending` (clinic-tts down).

clinic-tts has no published port (H11-C1): the request is made from inside the container.
"""

from __future__ import annotations

import argparse
import json
import sys

from services.speech.resynth import TtsUnavailable, post_prerender
from services.speech.template_audio import voice_templates


def from_catalog() -> list:
    from services.safety.templates.registry import TemplateRegistry, load_catalog

    reg = TemplateRegistry(load_catalog())
    reg.seed_approve_all()
    return [reg.current(k) for k in load_catalog()]


def from_db(only: list[str] | None = None) -> list:
    import psycopg

    from services.api.settings import get_settings
    from services.safety.pg import PgTemplateStore
    from services.safety.templates.registry import TemplateError, load_catalog

    settings = get_settings()
    out = []
    with psycopg.connect(**settings.conn_kwargs("superuser", settings.clinic_db_name)) as conn:
        store = PgTemplateStore(conn, deploy_profile=settings.clinic_deploy_profile)
        keys = [r[0] for r in conn.execute("SELECT key FROM clinic.templates ORDER BY key")]
        for key in only or keys or list(load_catalog()):
            try:
                out.append(store.current(key))
            except TemplateError:
                continue  # not approved / not effective: nothing to speak
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--catalog", action="store_true", help="dev: seed-approved catalog")
    ap.add_argument("--keys", nargs="+", default=None, help="DB: only these template keys")
    args = ap.parse_args(argv)
    pairs = from_catalog() if args.catalog else from_db(args.keys)
    templates = voice_templates(pairs)
    try:
        res = post_prerender(templates)
    except TtsUnavailable as exc:
        sys.stderr.write(f"clinic-tts unavailable ({exc}): nothing re-rendered\n")
        return 1
    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
