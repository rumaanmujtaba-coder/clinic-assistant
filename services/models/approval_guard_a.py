"""Second approval verdict from Qwen3Guard-Gen-4B ("A"), owner-gated (ADR 0016 §9, H19-C5).

Owner decision 2026-12-03: template / FAQ approval uses B (the shared 30B safety call). A is an
OPTIONAL second verdict that runs ONLY when BOTH hold:
  1. the operator passes the explicit flag (`--with-guard-a` in the approval tool), AND
  2. the operator answers `y` to an interactive prompt that says what will happen:
     "Start Qwen3Guard-4B, ~12.6 GiB, for N templates? [y/N]". Default is No; anything but y/yes
     is No; no terminal (stdin not a TTY) is No.
Otherwise nothing starts, NO request is sent to any 4B model, and each item records
  "second verdict (A): not run — owner declined/not requested".
When A runs, clinic-guard is stopped right after the batch, whatever happens (finally). A is never
used at runtime: nothing outside the approval tool imports this module (tested).

The start / stop / classify functions are injected so tests never touch Docker or a model.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass

FLAG = "--with-guard-a"
A_FOOTPRINT_GIB = 12.6  # measured pool footprint of clinic-guard (ADR 0002 / 0015)
NOT_RUN = "second verdict (A): not run — owner declined/not requested"


@dataclass(frozen=True)
class SecondVerdict:
    item_id: str
    ran: bool
    verdict: str | None  # safe | unsafe | controversial | error, when ran
    note: str  # NOT_RUN, or "second verdict (A): <verdict>"


def prompt_text(n: int) -> str:
    return f"Start Qwen3Guard-4B, ~{A_FOOTPRINT_GIB} GiB, for {n} templates? [y/N] "


def interactive_confirm(question: str) -> bool:
    """Real prompt: only an interactive terminal can say yes."""
    if not sys.stdin.isatty():
        return False
    try:
        answer = input(question)
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}


def second_verdicts(
    items: Sequence[tuple[str, str]],  # (item id, exact content to approve)
    *,
    with_guard_a: bool,
    confirm: Callable[[str], bool],
    start_guard: Callable[[], None],
    stop_guard: Callable[[], None],
    classify: Callable[[str], str],
) -> list[SecondVerdict]:
    if not items:
        return []
    if not with_guard_a or not confirm(prompt_text(len(items))):
        return [SecondVerdict(i, False, None, NOT_RUN) for i, _ in items]
    out: list[SecondVerdict] = []
    try:
        start_guard()
        for item_id, content in items:
            try:
                v = classify(content)
            except Exception:  # noqa: BLE001 - fail closed: an error is not a safe verdict
                v = "error"
            out.append(SecondVerdict(item_id, True, v, f"second verdict (A): {v}"))
    finally:
        stop_guard()  # right after the batch, always
    return out
