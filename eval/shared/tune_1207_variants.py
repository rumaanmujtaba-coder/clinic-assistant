"""Variants for eval/shared/tune_1207.py (owner brief 2026-12-07; TRAIN/DEV ONLY).

- classifier v4: `redflag-classifier-30b-v4` as committed in eb40425, frozen in
  prompts/redflag-classifier-30b-v4.json (written from the service module before this change).
- guard v2: `safety-classifier-30b-inbound-v2` (frozen literal from tune_53_variants.py).
"""

import json
from pathlib import Path

_V4 = json.loads(
    Path(__file__)
    .with_name("prompts")
    .joinpath("redflag-classifier-30b-v4.json")
    .read_text("utf-8")
)
_n53: dict = {}
_f53 = Path(__file__).with_name("tune_53_variants.py")
exec(compile(_f53.read_text("utf-8"), str(_f53), "exec"), _n53)  # noqa: S102

CLS = {"v4": {k: _V4[k] for k in ("prompt", "schema", "max_tokens")}}
GUARD = {"v2": _n53["INBOUND"]["v2"]}

# After (owner brief 2026-12-07): the service modules as changed in this step.
from services.safety import classifier as _clf  # noqa: E402
from services.safety import inbound as _inb  # noqa: E402

CLS["v5"] = {
    "prompt": _clf.PROMPT,
    "schema": _clf.schema(),
    "max_tokens": _clf.MAX_TOKENS,
    "enforce_si": True,
}
GUARD["v3"] = _inb.PROMPT
