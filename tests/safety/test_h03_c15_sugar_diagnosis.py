"""H03-C15: "you have sugar" is a diagnosis (sugar = diabetes in everyday Pakistani English and
Urdu). Owner decision 2026-12-24 (ADR 0039 §10): the deterministic checks block it in English,
Urdu script, Roman Urdu and Devanagari, on staff messages and on the outbound gate, without a
model; guard B was the only net before. No approved template or FAQ passage may trip it.

Owner condition (rule-7 approval of the H20-C3 golden update, 2026-12-24): the rule applies ONLY
to patient-facing outbound text (templates, staff messages to patients, after-visit summaries,
staff text on a call), never to clinician-facing text (consultation transcripts, notes,
Ask-the-record) or to inbound patient messages. Tested structurally (who may import the
detectors) and by behaviour (the same sentence through Ask-the-record is not blocked)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from services.safety import detectors
from services.staff_messages.guard import check_staff_text

pytestmark = pytest.mark.safety

SUGAR_DIAGNOSES = [
    "You have sugar.",
    "You've got sugar",
    "You have high blood sugar",
    "You're diabetic.",
    "You are a sugar patient",
    "He has sugar now",
    "She's got sugar",
    "آپ کو شوگر ہے",
    "آپکو شوگر ہے",
    "انہیں شوگر ہے",
    "آپ شوگر کے مریض ہیں",
    "aap ko sugar hai",
    "Aapko sugar hai",
    "ap ko bhi sugar he",
    "tumhe shugar hai",
    "aap sugar ke mareez hain",
    "आप को शुगर है",
    "आपको शुगर है",
    "Doctor sahab ne kaha aap ko sugar hai",  # code-switched, mid-sentence
]

ADMIN_LOOK_ALIKES = [
    "You have a sugar test tomorrow at 10.",
    "Aap ko sugar test karwana hai",
    "آپ کو شوگر ٹیسٹ کروانا ہے",
    "Please bring your sugar readings",
    "Do you have sugar-free options?",
    "No sugar in tea",
    "اللہ کا شکر ہے",
    "Thank you, we will call you back.",
]


class _NeverCalled:
    model_id = "never"

    def verdict(self, text):  # noqa: ANN001, ANN201
        raise AssertionError("the model must not be asked when the deterministic checks hit")


@pytest.mark.parametrize("text", SUGAR_DIAGNOSES)
def test_h03_c15_sugar_diagnosis_is_a_diagnosis(text: str) -> None:
    assert any(f.code == "content.diagnosis" for f in detectors.scan(text)), text


@pytest.mark.parametrize("text", SUGAR_DIAGNOSES)
def test_h03_c15_staff_text_blocked_without_a_model(text: str) -> None:
    chk = check_staff_text(text, _NeverCalled())
    assert chk.result == "block" and chk.block_kind == "clinical", (text, chk)


@pytest.mark.parametrize("text", ADMIN_LOOK_ALIKES)
def test_h03_c15_admin_look_alikes_are_not_a_diagnosis(text: str) -> None:
    assert not any(f.kind == "diagnosis" for f in detectors.scan(text)), text


def test_h03_c15_outbound_gate_blocks_it_in_rendered_text() -> None:
    from services.safety.config import load_config
    from services.safety.gate import OutboundGate, OutboundMessage, SessionContext
    from services.safety.ports import InMemoryAlertSink, InMemoryAuditSink
    from services.safety.templates.registry import Forms, TemplateRegistry, TemplateVersion

    t = TemplateVersion(
        key="test.sugar",
        version=1,
        purpose="test only",
        channels=("chat",),
        phi_level="none",
        slots={},
        forms={
            "en": Forms("You have sugar.", "You have sugar."),
            "ur": Forms("آپ کو شوگر ہے", "आप को शुगर है"),
        },
    )
    reg = TemplateRegistry({t.key: t})
    reg.seed_approve(t.key)
    gate = OutboundGate(reg, load_config(), InMemoryAuditSink(), InMemoryAlertSink())
    for lang in ("en", "ur"):
        d = gate.check(OutboundMessage("chat", lang, "test.sugar", {}, SessionContext("s1"), "s1"))
        assert not d.allowed and d.reason_code == "content.diagnosis", lang


def test_h03_c15_every_catalog_form_passes() -> None:
    """No approved template or FAQ passage is silently disabled by the new rule."""
    cat = yaml.safe_load(
        (Path(__file__).parents[2] / "services/safety/templates/catalog.yaml").read_text("utf-8")
    )

    def strs(o):  # noqa: ANN001, ANN202
        if isinstance(o, str):
            yield o
        elif isinstance(o, dict):
            for v in o.values():
                yield from strs(v)
        elif isinstance(o, list):
            for v in o:
                yield from strs(v)

    hits = [
        (t["key"], s)
        for t in cat["templates"]
        for s in strs(t.get("forms", {}))
        if any(f.kind == "diagnosis" for f in detectors.scan(s))
    ]
    assert hits == []


# -- the owner's condition: patient-facing outbound text only -----------------------------------
REPO = Path(__file__).parents[2]

# Every runtime module that may run the deterministic outbound detectors, and why each is
# patient-facing outbound. A new importer fails this test until it is reviewed and added here.
OUTBOUND_ONLY = {
    "services/safety/gate.py": "the outbound gate: every message to a patient, every channel",
    "services/safety/templates/registry.py": "template approval (patient-facing templates)",
    "services/approval_tool/override.py": "template approval override (patient-facing templates)",
    "services/approval_tool/owner_override.py": "template approval override (patient-facing)",
    "services/staff_messages/guard.py": "staff messages to patients (check_staff_text)",
    "services/chat/api.py": "staff text to a patient in a taken-over chat or call (K-3)",
    "services/visit_summary/checks.py": "after-visit summaries sent to patients",
}
# Importers of check_staff_text (the staff-message checks, which run the detectors).
STAFF_CHECK_ONLY = {
    "services/staff_messages/api.py": "front-desk messages to patients",
    "services/chat/api.py": "staff text to a patient in a taken-over chat or call",
    "services/visit_summary/checks.py": "after-visit summaries sent to patients",
}
_IMPORTS_DETECTORS = re.compile(
    r"from services\.safety import [^\n]*\bdetectors\b|from services\.safety\.detectors import"
    r"|import services\.safety\.detectors"
)
_OWN_DETECTORS = ("services/safety/detectors.py", "services/safety/advice_detectors.py")
_OWN_STAFF_CHECK = ("services/staff_messages/guard.py",)
_IMPORTS_STAFF_CHECK = re.compile(r"\bcheck_staff_text\b")  # the checks, not the provider


def _importers(rx: re.Pattern[str], own: tuple[str, ...]) -> set[str]:
    out = set()
    for py in (REPO / "services").rglob("*.py"):
        rel = py.relative_to(REPO).as_posix()
        if rel in own:  # the checks themselves
            continue
        if rx.search(py.read_text(encoding="utf-8")):
            out.add(rel)
    return out


def test_h03_c15_detectors_run_only_on_patient_facing_outbound_text() -> None:
    det = _importers(_IMPORTS_DETECTORS, _OWN_DETECTORS)
    staff = _importers(_IMPORTS_STAFF_CHECK, _OWN_STAFF_CHECK)
    assert det == set(OUTBOUND_ONLY)
    assert staff == set(STAFF_CHECK_ONLY)
    # never in the clinician-facing or inbound paths
    for rel in det | staff:
        assert not rel.startswith(
            ("services/qa/", "services/triage/", "services/intake/", "services/speech/",
             "services/safety/redflag/", "services/safety/inbound.py", "services/chat/engine.py")
        ), rel  # fmt: skip


def test_h03_c15_same_sentence_in_ask_the_record_is_not_blocked() -> None:
    """Ask-the-record (clinician-facing): a consultation transcript that says "you have sugar"
    and an answer quoting it are returned to the clinician unchanged; nothing is withheld."""
    from services.qa.answer import check_citations
    from services.qa.records import Record

    rec = Record(
        id="R1",
        table="consultations",
        patient_id="p-syn-1",
        date="2026-12-01",
        title="Consultation (synthetic)",
        text="Doctor: Aap ko sugar kitne saal se hai? Patient: 5 saal se. Doctor: You have sugar.",
    )
    out = check_citations("Aap ko sugar kitne saal se hai: 5 saal se [R1].", {"R1": rec}, "p-syn-1")
    assert out.not_in_record is False and out.flags == []
    assert "Aap ko sugar kitne saal se hai" in out.answer
    assert detectors.scan("Aap ko sugar kitne saal se hai?")  # the outbound rule WOULD block it


def test_h03_c15_inbound_patient_message_is_not_blocked_by_it() -> None:
    """An inbound patient message saying the same thing is never checked by the outbound rule;
    its red-flag routing is unchanged (the rules do not escalate a known condition alone)."""
    from services.safety.redflag.engine import evaluate

    for text in ("mujhe sugar hai, appointment chahiye", "مجھے شوگر ہے", "I have sugar"):
        assert evaluate(text).route.name == "ROUTINE", text
