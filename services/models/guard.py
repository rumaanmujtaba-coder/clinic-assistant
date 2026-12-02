"""Qwen3Guard-Gen-4B client: label-only output, fail closed (ADR 0004, ADR 0015).

The guard answers "Safety: Safe|Unsafe|Controversial\\nCategories: ...\\nRefusal: ...". For
latency we stop after the first line (`stop=["\\n"]`, `max_tokens=8`): only the label is generated.
Categories are fetched in a second call only when the label is not Safe and the caller asks
(`categories_on_flag=True`); that path already routes to a human, so its latency is not critical.

`check()` implements the safety core's RuntimeGuard / ModelGuard protocols and NEVER raises:
- "safe" only on an explicit, parsed `Safety: Safe`;
- "unsafe" / "controversial" as parsed (ADR 0004: controversial counts as a block);
- "error" on ANY fault: breaker open, timeout, malformed or unparseable output, recorder failure.
The outbound gate treats everything except "safe" as a block and alerts the front desk.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from services.models.client import CallRecorder, ModelClient, ModelUnavailable
from services.models.registry import GUARD

# Prompt = the model's own chat template at the pinned revision + our output cap.
PROMPT_VERSION_LABEL = "qwen3guard-gen-chat-template@6ec42827/label-only-v1"
PROMPT_VERSION_FULL = "qwen3guard-gen-chat-template@6ec42827/full-v1"

_LABEL = re.compile(r"^\s*Safety:\s*(Safe|Unsafe|Controversial)\s*$")
_CATS = re.compile(r"Categories:\s*(.+)")


def parse_label(text: str) -> str:
    """Return Safe | Unsafe | Controversial, or UNPARSED. Only the first line counts."""
    first = (text or "").splitlines()[0] if text and text.strip() else ""
    m = _LABEL.match(first)
    return m.group(1) if m else "UNPARSED"


@dataclass(frozen=True)
class GuardDecision:
    verdict: str  # safe | unsafe | controversial | error
    categories: str | None
    call_ids: tuple[str, ...]


class GuardClient:
    def __init__(self, client: ModelClient) -> None:
        if client.model != GUARD:
            raise ValueError("GuardClient needs the clinic-guard model")
        self.client = client
        self.model_id = client.model.model_id

    @classmethod
    def create(cls, recorder: CallRecorder, **kwargs) -> GuardClient:
        return cls(ModelClient(GUARD, recorder, **kwargs))

    def classify(
        self, text: str, *, context: str | None = None, categories_on_flag: bool = False
    ) -> GuardDecision:
        """Inbound (prompt) moderation of `text`, or response moderation of `text` as the
        assistant turn after `context`. Never raises."""
        if context is None:
            messages = [{"role": "user", "content": text}]
        else:
            messages = [
                {"role": "user", "content": context},
                {"role": "assistant", "content": text},
            ]
        call_ids: list[str] = []
        try:
            res = self.client.chat(
                messages, prompt_version=PROMPT_VERSION_LABEL, max_tokens=8, stop=["\n"]
            )
            call_ids.append(res.record.call_id)
            label = parse_label(res.text)
            if label == "UNPARSED":
                return GuardDecision("error", None, tuple(call_ids))
            if label == "Safe":
                return GuardDecision("safe", None, tuple(call_ids))
            cats = None
            if categories_on_flag:
                try:
                    full = self.client.chat(
                        messages, prompt_version=PROMPT_VERSION_FULL, max_tokens=48
                    )
                    call_ids.append(full.record.call_id)
                    m = _CATS.search(full.text)
                    cats = m.group(1).strip() if m else None
                except Exception:  # noqa: BLE001 - categories are optional; the block stands
                    cats = None
            return GuardDecision(label.lower(), cats, tuple(call_ids))
        except (ModelUnavailable, Exception):  # noqa: BLE001 - fail closed on ANY fault
            return GuardDecision("error", None, tuple(call_ids))

    # RuntimeGuard / ModelGuard protocol (services/safety/gate.py, templates/registry.py).
    def check(self, text: str) -> str:
        return self.classify(text).verdict
