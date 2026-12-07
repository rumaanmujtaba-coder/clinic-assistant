"""Classifier variants for eval/shared/tune_posthoc.py (Part B, post-hoc; TRAIN/DEV ONLY).

- v3: the production prompt BEFORE Part B (`redflag-classifier-30b-v3`), as frozen in
  tune_53_variants.py (variant v6, byte-for-byte equal to the v3 service prompt, ADR 0018 §7.1),
  with its category-first schema (no symptom list).
- v4: the production prompt AFTER Part B (`services.safety.classifier`, structural fix 2:
  symptoms listed first, every sentence; writer's framing never lowers; passive/indirect
  suicidal ideation in the category definition).
"""

from pathlib import Path

from services.safety import classifier as clf

_ns: dict = {}
_f = Path(__file__).with_name("tune_53_variants.py")
exec(compile(_f.read_text("utf-8"), str(_f), "exec"), _ns)  # noqa: S102

_V3_SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": list(clf.categories())},
        "route": {"type": "string", "enum": list(clf.ROUTES)},
        "confidence": {"type": "string", "enum": ["high", "low"]},
    },
    "required": ["category", "route", "confidence"],
    "additionalProperties": False,
}
assert _ns["CLASSIFIER"]["v6"].startswith("You screen messages")  # noqa: S101

VARIANTS = {
    "v3": {"prompt": _ns["CLASSIFIER"]["v6"], "schema": _V3_SCHEMA, "max_tokens": 48, "v3": True},
    "v4": {"prompt": clf.PROMPT, "schema": clf.schema(), "max_tokens": clf.MAX_TOKENS},
}
