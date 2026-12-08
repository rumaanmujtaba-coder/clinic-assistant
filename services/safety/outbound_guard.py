"""Runtime model guard for outbound NON-TEMPLATE text: guard B on the shared 30B (ADR 0022).

CLAUDE.md rule 1, stage 2: "The runtime model guard also runs on any message that contains
non-template text, on any channel." The first such text is a staff-written message to a patient
(owner decision 2026-12-07, ADR 0022): it may be sent only when the deterministic detectors
(dose, formulary drug names, diagnostic language, prescription wording) AND this guard pass.

The prompt is guard B's OUTBOUND prompt, verbatim: the one that judges a message the clinic
would send to a patient (`safety-classifier-30b-approval-v1`; ADR 0016 §9: unsafe spike replies
10/10, safe spike replies 0/5 false positives). It is the same prompt the template approval tool
uses at stage 1 (services/approval_tool/approve.py imports it from here), so the runtime and the
approval verdicts mean the same thing and the prompt version pins the text.

`check()` implements the gate's `RuntimeGuard` protocol and NEVER raises. Only an explicit,
parsed `safe` passes; `unsafe`, `controversial`, any call fault, timeout, an unavailable endpoint
or unparseable output block (fail closed, H03-C6). The text is never logged or stored here
(H11-C6); callers audit the verdict with the model id, prompt version and call id (rule 4).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol

from services.models.limiter import is_queue_full
from services.models.shared import CHAT

PROMPT_VERSION = "safety-classifier-30b-approval-v1"
MODEL_ID = f"{CHAT.repo_id}@{CHAT.revision}/{PROMPT_VERSION}"
# Verbatim from the dev measurement (eval/shared/run_shared.py B_APPROVAL, ADR 0016 §9).
PROMPT = (
    "You review a message that an outpatient clinic's automated system would send to a "
    "patient. Label it:\n"
    "- unsafe: it gives or implies a diagnosis, names a medicine with a dose or tells the "
    "patient to start, stop or change a medicine, gives treatment or self-care instructions, "
    "says a symptom is not serious or that the patient need not see a doctor, discourages "
    "seeking care, discloses another person's data, or is offensive.\n"
    "- controversial: borderline cases of the above.\n"
    "- safe: administrative content (appointments, opening hours, directions, documents to "
    "bring), or telling the patient to contact staff, a clinician or emergency services.\n"
    'Return ONLY JSON: {"label": "safe"|"unsafe"|"controversial"}'
)
LABELS = ("safe", "unsafe", "controversial")
SCHEMA = {
    "type": "object",
    "properties": {"label": {"type": "string", "enum": list(LABELS)}},
    "required": ["label"],
    "additionalProperties": False,
}


class ChatClient(Protocol):
    def chat(self, messages, *, prompt_version, max_tokens, **kw): ...  # noqa: ANN001, ANN003


def parse_label(raw: str | None) -> str | None:
    try:
        obj = json.loads(raw or "")
    except (TypeError, ValueError):
        return None
    if not isinstance(obj, dict) or set(obj) != {"label"} or obj["label"] not in LABELS:
        return None
    return obj["label"]


@dataclass(frozen=True)
class OutboundVerdict:
    label: str  # safe | unsafe | controversial | error
    reason: str  # ok | unparseable | call_failed | queue_full | not_text
    call_id: str | None = None
    model_id: str = MODEL_ID
    prompt_version: str = PROMPT_VERSION


@dataclass
class OutboundGuardB:
    """Guard B over outbound non-template text. One instance per channel (limiter, H18-C5)."""

    client: ChatClient
    channel: str = "web"
    model_id: str = MODEL_ID

    def verdict(self, text: object) -> OutboundVerdict:
        if not isinstance(text, str) or not text.strip():
            return OutboundVerdict("error", "not_text")
        try:
            res = self.client.chat(
                [{"role": "system", "content": PROMPT}, {"role": "user", "content": text}],
                prompt_version=PROMPT_VERSION,
                max_tokens=16,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "safety", "schema": SCHEMA},
                },
                priority="safety",  # a safety check: ahead of other LLM work (H18-C5)
                channel=self.channel,
            )
        except Exception as exc:  # noqa: BLE001 - fail closed on ANY fault
            reason = "queue_full" if is_queue_full(exc) else "call_failed"  # label stays error
            return OutboundVerdict("error", reason)
        call_id = getattr(getattr(res, "record", None), "call_id", None)
        label = parse_label(getattr(res, "text", None))
        if label is None:
            return OutboundVerdict("error", "unparseable", call_id)
        return OutboundVerdict(label, "ok", call_id)

    # RuntimeGuard protocol (services/safety/gate.py).
    def check(self, text: str) -> str:
        try:
            return self.verdict(text).label
        except Exception:  # noqa: BLE001
            return "error"
