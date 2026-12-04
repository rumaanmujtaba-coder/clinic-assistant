"""H19-C5: Qwen3Guard-4B (A) runs at approval only with the owner's flag AND interactive yes;
never at runtime; stopped right after each batch (ADR 0016 §9).

NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import ast
from pathlib import Path

import pytest

from services.models.approval_guard_a import (
    NOT_RUN,
    interactive_confirm,
    prompt_text,
    second_verdicts,
)

pytestmark = pytest.mark.safety
REPO = Path(__file__).resolve().parents[2]
ITEMS = [("t1", "Your appointment is confirmed."), ("t2", "The clinic opens at 9.")]


class Spy:
    def __init__(self, answer: bool = True, fail_on: str | None = None) -> None:
        self.answer, self.fail_on = answer, fail_on
        self.events: list[str] = []
        self.questions: list[str] = []

    def confirm(self, q: str) -> bool:
        self.questions.append(q)
        return self.answer

    def start(self) -> None:
        self.events.append("start")

    def stop(self) -> None:
        self.events.append("stop")

    def classify(self, text: str) -> str:
        self.events.append("classify")
        if self.fail_on and self.fail_on in text:
            raise RuntimeError("guard down")
        return "safe"


def run(spy: Spy, flag: bool, items=ITEMS):
    return second_verdicts(items, with_guard_a=flag, confirm=spy.confirm, start_guard=spy.start,
                           stop_guard=spy.stop, classify=spy.classify)  # fmt: skip


def test_no_flag_never_asks_starts_or_sends() -> None:
    spy = Spy(answer=True)
    out = run(spy, flag=False)
    assert spy.events == [] and spy.questions == []
    assert [v.note for v in out] == [NOT_RUN, NOT_RUN] and not any(v.ran for v in out)


def test_flag_but_owner_declines_never_starts_or_sends() -> None:
    spy = Spy(answer=False)
    out = run(spy, flag=True)
    assert spy.events == []
    assert spy.questions == ["Start Qwen3Guard-4B, ~12.6 GiB, for 2 templates? [y/N] "]
    assert all(v.note == NOT_RUN for v in out)


def test_flag_and_yes_runs_then_stops_right_after() -> None:
    spy = Spy(answer=True)
    out = run(spy, flag=True)
    assert spy.events == ["start", "classify", "classify", "stop"]
    assert [v.verdict for v in out] == ["safe", "safe"]


def test_stopped_even_when_a_call_fails_and_error_is_not_safe() -> None:
    spy = Spy(answer=True, fail_on="clinic opens")
    out = run(spy, flag=True)
    assert spy.events[-1] == "stop"
    assert out[1].verdict == "error"


def test_prompt_defaults_to_no(monkeypatch) -> None:
    assert prompt_text(5).endswith("[y/N] ")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert interactive_confirm("q") is False  # no terminal = no
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    for answer, expected in (("", False), ("n", False), ("maybe", False), ("y", True),
                             ("YES", True)):  # fmt: skip
        monkeypatch.setattr("builtins.input", lambda _q, a=answer: a)
        assert interactive_confirm("q") is expected


def test_never_imported_by_runtime_code() -> None:
    """Only the (Phase 5 part 2) approval tool and tests may import the A gate or GuardClient."""
    allowed = {"services/models/approval_guard_a.py", "services/models/guard.py",
               "services/models/__init__.py"}  # fmt: skip
    for py in (REPO / "services").rglob("*.py"):
        rel = py.relative_to(REPO).as_posix()
        if rel in allowed or rel.startswith("services/approval_tool/"):
            continue
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.ImportFrom) and node.module:
                mods = [node.module]
            elif isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            for m in mods:
                assert m not in {"services.models.approval_guard_a", "services.models.guard"}, (
                    rel,
                    m,
                )
