"""Safety tests for H19: common-mode failure of the shared 30B doing intent and safety (ADR 0016).

See docs/safety/hazard-log.md. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.safety
REPO = Path(__file__).resolve().parents[2]


def test_h19_c1_redflag_rules_do_not_depend_on_any_model() -> None:
    """H19-C1: the deterministic red-flag engine imports no model client, so a model fault or a
    model blind spot cannot switch the rules off."""
    for py in (REPO / "services/safety/redflag").rglob("*.py"):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for n in names:
                assert not n.startswith(("services.models", "openai", "httpx", "urllib.request")), (
                    py,
                    n,
                )


@pytest.mark.skip(reason="implemented in Phase 5 part 2 (classifier wiring)")
def test_h19_c3_safety_check_is_a_separate_call() -> None:
    """H19-C3: the inbound safety check is its own call with its own prompt version, never a
    field of the intent call."""


@pytest.mark.skip(reason="implemented in Phase 5 part 2 (classifier wiring)")
def test_h19_c4_classifier_outage_escalates() -> None:
    """H19-C4: chat endpoint unavailable -> free text counts as a red flag and goes to staff."""
