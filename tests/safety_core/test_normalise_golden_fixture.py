"""The H20-C3 golden (tests/fixtures/normalise_golden.json) is excluded from detect-secrets
because it is all sha256 digests. This test is what makes that exclusion safe: the file may hold
nothing but 64-hex digests (keys and values) and the pattern booleans, so no text and no secret
can hide in it."""

import json
import re
from pathlib import Path

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "normalise_golden.json"
HEX = re.compile(r"^[0-9a-f]{64}$")


def test_golden_contains_only_digests() -> None:
    g = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert set(g) == {"texts", "sessions", "patterns"}
    for kind in ("texts", "sessions"):
        assert g[kind], kind
        for k, v in g[kind].items():
            assert HEX.match(k) and isinstance(v, str) and HEX.match(v), kind
    for k, v in g["patterns"].items():
        assert isinstance(v, bool) or (isinstance(v, str) and HEX.match(v)), k
