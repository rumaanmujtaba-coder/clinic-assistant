"""Staff-message check: detectors AND guard B, or not sent (owner 2026-12-07, ADR 0022).

CLAUDE.md rule 1, stage 2: a staff message is non-template text, so the runtime model guard must
pass before it reaches a patient. Order (both must pass):

1. the deterministic detectors (services.safety.detectors: dose patterns, formulary drug names,
   diagnostic language, prescription wording) and the widened checks (services.safety.
   advice_detectors: result disclosure, reassurance, "no need to come in", medication changes,
   "you don't have ..."; owner 2026-12-07, ADR 0023 §1) - a hit blocks without calling the model;
2. guard B, the outbound prompt on the shared 30B (services.safety.outbound_guard).

Anything but an explicit `safe` blocks. If the guard is unavailable (endpoint down or its
identity check failing, limiter queue full, timeout, unparseable answer) the message is NOT
sent: fail closed (H03-C6). Staff are told why: a clinical block says "Clinical advice must come
from a clinician — please phone the patient"; an unavailable check says to phone the patient.

The provider builds guard B lazily inside the backend process (no model call at import or
startup) and re-checks a down endpoint at most every `recheck_s` seconds.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from services.safety import advice_detectors, detectors
from services.safety.outbound_guard import OutboundGuardB, OutboundVerdict

UNAVAILABLE = "guard.unavailable_non_template_text"
NOT_SAFE = "guard.not_safe"
GUARD_ERROR = "guard.error"


@dataclass(frozen=True)
class StaffCheck:
    result: str  # pass | block
    reason_code: str
    detector_codes: tuple[str, ...] = ()
    verdict: OutboundVerdict | None = None  # set when guard B ran

    @property
    def block_kind(self) -> str | None:
        """`clinical` (clinical content found) | `unavailable` (no verdict) | None (passed)."""
        if self.result == "pass":
            return None
        if self.detector_codes or self.reason_code == NOT_SAFE:
            return "clinical"
        return "unavailable"


def check_staff_text(text: str, guard: object | None) -> StaffCheck:
    """Never raises. `guard`: an OutboundGuardB-like object with `verdict(text)`, or a plain
    RuntimeGuard with `check(text) -> label`; None = no guard available (blocks)."""
    try:
        found = [*detectors.scan(text), *advice_detectors.scan(text)]  # H03-C5 + H03-C11
        codes = tuple(dict.fromkeys(f.code for f in found))
    except Exception:  # noqa: BLE001 - a detector fault is not a pass
        return StaffCheck("block", "detector.error")
    if codes:
        return StaffCheck("block", codes[0], codes)
    if guard is None:
        return StaffCheck("block", UNAVAILABLE)
    try:
        if hasattr(guard, "verdict"):
            v = guard.verdict(text)
        else:
            v = OutboundVerdict(guard.check(text), "ok", None, getattr(guard, "model_id", "?"))
    except Exception:  # noqa: BLE001 - fail closed
        return StaffCheck("block", GUARD_ERROR)
    if v.label == "safe":
        return StaffCheck("pass", "pass", (), v)
    if v.label in ("unsafe", "controversial"):
        return StaffCheck("block", NOT_SAFE, (), v)
    return StaffCheck("block", GUARD_ERROR, (), v)


class StaffGuardProvider:
    """Process-wide guard B for staff text. `get()` returns None while the chat endpoint is not
    available (identity pin, ADR 0016 §3), so the caller blocks with UNAVAILABLE."""

    def __init__(
        self,
        build: Callable[[], tuple[object, Callable[[], bool], Callable[[], object]]] | None = None,
        recheck_s: float = 15.0,
    ) -> None:
        self._build = build or _default_build
        self._lock = threading.Lock()
        self._built: tuple[object, Callable[[], bool], Callable[[], object]] | None = None
        self._last_check = 0.0
        self.recheck_s = recheck_s

    def get(self) -> object | None:
        try:
            with self._lock:
                if self._built is None:
                    self._built = self._build()
                    self._last_check = time.monotonic()
                guard, available, recheck = self._built
                if not available() and time.monotonic() - self._last_check >= self.recheck_s:
                    self._last_check = time.monotonic()
                    recheck()
                return guard if available() else None
        except Exception:  # noqa: BLE001 - no guard = blocked
            return None


def _default_build() -> tuple[object, Callable[[], bool], Callable[[], object]]:
    from services.models.shared import CHAT, SharedModelClient, process_monitor

    monitor = process_monitor()  # the process-wide monitor (H-1), checked every 180 s
    monitor.start()  # idempotent
    client = SharedModelClient(CHAT, monitor, _BoundedRecorder())
    return (
        OutboundGuardB(client, channel="web"),
        lambda: monitor.available("chat"),
        lambda: monitor.check("chat"),
    )


class _BoundedRecorder:
    """Keeps the last 50 call records in memory; each verdict's call id, model id and prompt
    version go into the staff message's audit entry (rule 4)."""

    def __init__(self) -> None:
        self.rows: list[object] = []

    def record(self, rec: object) -> None:
        self.rows = [*self.rows[-49:], rec]
