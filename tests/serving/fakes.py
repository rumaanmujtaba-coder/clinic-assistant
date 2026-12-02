"""Fakes for the model client: scripted transport and a manual clock."""

from __future__ import annotations

from services.models.client import TransportError


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


def reply(text: str, model: str = "clinic-guard", finish: str = "stop") -> dict:
    return {"model": model, "choices": [{"message": {"content": text}, "finish_reason": finish}]}


class ScriptedTransport:
    """Each step: a dict (reply), an exception, or ("slow", seconds, result)."""

    def __init__(self, steps: list, clock: Clock | None = None) -> None:
        self.steps = list(steps)
        self.calls: list[tuple[str, dict, float]] = []
        self.clock = clock

    def post_json(self, url: str, body: dict, timeout_s: float) -> dict:
        self.calls.append((url, body, timeout_s))
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, tuple) and step[0] == "slow":
            _, secs, result = step
            if self.clock is not None:
                self.clock.t += min(secs, timeout_s)
            if secs > timeout_s:
                raise TransportError("TimeoutError", retryable=True)
            step = result
        if isinstance(step, Exception):
            raise step
        return step


DOWN = TransportError("URLError", retryable=True)
