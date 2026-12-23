"""Content check of every after-visit-summary text: on each draft, each edit and at approval
(ADR 0034 §4; rule 1; H03-C14).

Order (all must pass; anything else blocks, fail closed):

1. structure: not empty; the approved safety-net line (`avs.safety_net`) is approved and still
   present verbatim (a clinician's edit cannot remove it);
2. AVS result checks (this module): a lab value with a unit ("7.4 %", "140 mg/dL"), a blood
   pressure reading ("130/85"), or a result word (normal, abnormal, positive, negative, raised,
   elevated, borderline, نارمل, مثبت, منفی ...);
3. the outbound deterministic detectors (dose, formulary drug names, diagnosis words, named
   conditions, prescription wording) and the widened checks (result disclosure, reassurance,
   no-need-to-attend, medication change, "you don't have"), as for staff messages (ADR 0022 /
   0023 §1);
4. guard B, the outbound prompt on the shared 30B (`safety-classifier-30b-approval-v1`): only an
   explicit, parsed `safe` passes; unsafe / controversial / error / unavailable block.

Steps 1-3 never call a model; guard B runs only when they pass. The clinician sees why a text is
blocked (reason code, all codes, clinical vs unavailable).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from services.safety.outbound_guard import OutboundVerdict
from services.staff_messages.guard import check_staff_text

_LAB_UNIT = (
    r"mg ?/ ?dl|mmol ?/ ?l|g ?/ ?dl|g ?/ ?l|mmhg|iu ?/ ?l|u ?/ ?l|ng ?/ ?ml|pg ?/ ?ml|"
    r"[uµ]mol ?/ ?l|meq ?/ ?l|10\^9 ?/ ?l|/ ?mm3|/ ?ul|bpm|%"
)
_LAB_VALUE = re.compile(rf"(?<![\w.])\d+(?:[.,]\d+)?\s?(?:{_LAB_UNIT})(?![a-z])", re.IGNORECASE)
_BP = re.compile(r"(?<![\d/])\d{2,3}\s?/\s?\d{2,3}(?![\d/])")
_RESULT_WORD = re.compile(
    r"(?<![\w])(?:normal|abnormal|positive|negative|elevated|raised|borderline|"
    r"out of range|within range|in range|came back|reported as)(?![\w])"
    r"|نارمل|مثبت|منفی|نارمل نہیں|رپورٹ آ گئی|نتیجہ آ گیا",
    re.IGNORECASE,
)

EMPTY = "avs.empty"
SAFETY_NET_NOT_APPROVED = "avs.safety_net_not_approved"
SAFETY_NET_MISSING = "avs.safety_net_missing"


@dataclass(frozen=True)
class AvsCheck:
    result: str  # pass | block
    reason_code: str
    codes: tuple[str, ...] = ()
    verdict: OutboundVerdict | None = None  # set when guard B ran

    @property
    def block_kind(self) -> str | None:
        """`clinical` (clinical content found) | `unavailable` (no verdict) | `structure` | None."""
        if self.result == "pass":
            return None
        if self.reason_code.startswith("avs."):
            return "structure"
        if self.reason_code.startswith("content.") or self.reason_code == "guard.not_safe":
            return "clinical"
        return "unavailable"


def avs_scan(text: str) -> list[str]:
    codes = []
    if _LAB_VALUE.search(text):
        codes.append("content.lab_value")
    if _BP.search(text):
        codes.append("content.bp_reading")
    if _RESULT_WORD.search(text):
        codes.append("content.result_word")
    return codes


def check_avs_text(text: str, guard: object | None, safety_net: str | None) -> AvsCheck:
    """Never raises. `safety_net`: the approved `avs.safety_net` display text for this language,
    or None when it is not approved (blocks). `guard`: guard B, or None (blocks)."""
    try:
        if not isinstance(text, str) or not text.strip():
            return AvsCheck("block", EMPTY, (EMPTY,))
        if not safety_net:
            return AvsCheck("block", SAFETY_NET_NOT_APPROVED, (SAFETY_NET_NOT_APPROVED,))
        if safety_net not in text:
            return AvsCheck("block", SAFETY_NET_MISSING, (SAFETY_NET_MISSING,))
        own = avs_scan(text)
    except Exception:  # noqa: BLE001 - a check fault is not a pass
        return AvsCheck("block", "detector.error", ("detector.error",))
    if own:
        # Run the shared detectors too (no model call) so the clinician sees every reason.
        from services.safety import advice_detectors, detectors  # noqa: PLC0415

        try:
            more = [f.code for f in (*detectors.scan(text), *advice_detectors.scan(text))]
        except Exception:  # noqa: BLE001
            more = ["detector.error"]
        codes = tuple(dict.fromkeys([*own, *more]))
        return AvsCheck("block", codes[0], codes)
    chk = check_staff_text(text, guard)  # detectors + widened checks; guard B only if clean
    codes = chk.detector_codes or ((chk.reason_code,) if chk.result != "pass" else ())
    return AvsCheck(chk.result, chk.reason_code, tuple(codes), chk.verdict)
