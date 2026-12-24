"""Process-wide model wrappers for the patient chat (ADR 0023 §2).

Built lazily on the first chat turn (no model call at import or startup), over ONE
SharedModelClient for the shared 30B (DGX-4 via clinic-egress; never a 4B model, rule 15), with
the ADR 0016 §3 identity monitor. While the endpoint is unavailable `get()` returns None and the
engine fails safe (classifier -> "AI check unavailable" hand-off, guard B -> hand-off, intent ->
hand-off); a down endpoint is re-checked at most every `recheck_s` seconds.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from services.chat.engine import ChatModels


class ChatModelProvider:
    def __init__(
        self,
        build: Callable[[], tuple[ChatModels, Callable[[], bool], Callable[[], object]]]
        | None = None,
        recheck_s: float = 15.0,
        channel: str = "chat",
    ) -> None:
        self._build = build or (lambda: _default_build(channel))
        self._lock = threading.Lock()
        self._built: tuple[ChatModels, Callable[[], bool], Callable[[], object]] | None = None
        self._last = 0.0
        self.recheck_s = recheck_s

    def get(self) -> ChatModels | None:
        try:
            with self._lock:
                if self._built is None:
                    self._built = self._build()
                    self._last = time.monotonic()
                models, available, recheck = self._built
                if not available() and time.monotonic() - self._last >= self.recheck_s:
                    self._last = time.monotonic()
                    recheck()
                return models if available() else None
        except Exception:  # noqa: BLE001 - no models = every check fails safe
            return None

    def available(self) -> bool:
        return self.get() is not None


def _default_build(
    channel: str = "chat",
) -> tuple[ChatModels, Callable[[], bool], Callable[[], object]]:
    """`channel` selects the per-channel timeouts (voice: 2 s safety calls, 1 s queue wait)."""
    from services.chat.nlu import NluClassifier
    from services.models.shared import CHAT, SharedModelClient, process_monitor
    from services.safety.classifier import RedFlagClassifier
    from services.safety.inbound import InboundSafetyCheck
    from services.staff_messages.guard import _BoundedRecorder

    monitor = process_monitor()  # ONE monitor per process, started at app startup (H-1)
    monitor.start()  # idempotent: no second thread if the lifespan already started it
    client = SharedModelClient(CHAT, monitor, _BoundedRecorder())
    models = ChatModels(
        RedFlagClassifier(client, channel=channel),
        InboundSafetyCheck(client, channel=channel),
        NluClassifier(client, channel=channel),  # ADR 0040: one understanding call
    )
    return models, lambda: monitor.available("chat"), lambda: monitor.check("chat")
