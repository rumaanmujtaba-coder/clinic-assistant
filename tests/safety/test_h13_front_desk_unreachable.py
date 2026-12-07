"""Safety placeholders for H13: An outage makes the front desk unreachable.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.safety


_MODEL_MODULES = (
    "services.models",
    "services.safety.classifier",
    "services.safety.inbound",
    "services.approval_tool",
)
_HOSTED_OR_HTTP_CLIENTS = ("httpx", "requests", "openai", "anthropic", "aiohttp")


_REPO = Path(__file__).resolve().parents[2]


def _file_of(module: str) -> Path | None:
    base = _REPO.joinpath(*module.split("."))
    for cand in (base.with_suffix(".py"), base / "__init__.py"):
        if cand.is_file():
            return cand
    return None


def _imports_of(module: str) -> set[str]:
    path = _file_of(module)
    assert path is not None, module
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            out.add(node.module)
            out.update(f"{node.module}.{a.name}" for a in node.names)
    return out


def _closure(root: str) -> set[str]:
    """Every `services.*` module reachable by imports from `root` (static, transitive)."""
    seen: set[str] = set()
    todo = [root]
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        seen.add(m)
        todo.extend(i for i in _imports_of(m) if i.startswith("services.") and _file_of(i))
    return seen


def test_h13_c1_non_ai_paths_no_gpu() -> None:
    """H13-C1: Web booking, DTMF menu, transfer and callback queue have no GPU service
    dependency.

    Phase 6 part 2a (ADR 0021) built web booking, identity verification, the waitlist (SMS
    keyword / DTMF `1`), the front-desk console APIs and the staff queue in
    `services.frontdesk`. Statically, nothing reachable from its API imports a model client,
    the classifier, the inbound guard or an HTTP client library (positive control: the
    approval tool DOES reach `services.models`). The only network probe is the
    assistant-status check, which uses the configured on-premises URL and only decides a banner.
    Behaviourally, tests/frontdesk books, verifies, offers and accepts with no model service
    running (none is started by the test suite)."""
    reach = _closure("services.frontdesk.api")
    assert "services.frontdesk.scheduling" in reach and "services.safety.gate" in reach
    bad = {m for m in reach if m.startswith(_MODEL_MODULES)}
    assert bad == set(), bad
    third_party = set().union(*(_imports_of(m) for m in reach))
    assert not {i for i in third_party if i.split(".")[0] in _HOSTED_OR_HTTP_CLIENTS}
    # positive control: the check sees a model dependency where there is one
    assert any(m.startswith("services.models") for m in _closure("services.approval_tool.approve"))


@pytest.mark.skip(reason="implemented in Phase 16")
def test_h13_c2_degradation_rows_fault_injection() -> None:
    """H13-C2: Fault injection for every row of the degradation table (M-18)."""


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h13_c3_static_fallback_page() -> None:
    """H13-C3: Static fallback page with the clinic phone number."""


@pytest.mark.skip(reason="implemented in Phase 7")
def test_h13_c4_pbx_overflow_documented() -> None:
    """H13-C4: SIP: PBX overflow to the front desk when the voice service is down."""
