"""H03-C11: widened deterministic checks for result disclosure and reassurance (owner decision
2026-12-07, ADR 0023 §1). Guard B is no longer the only net for clinical advice phrased as
reassurance: the deterministic checks block it in English, Urdu script, Roman Urdu and
code-switched text, on staff messages and on the outbound gate, without calling a model."""

from __future__ import annotations

import pytest
import yaml

from eval.shared.advice_dev_examples import ADMIN, CLINICAL
from eval.shared.staff_guard_probe import ADMIN as PROBE_ADMIN
from eval.shared.staff_guard_probe import CLINICAL as PROBE_CLINICAL
from services.safety import advice_detectors
from services.staff_messages.guard import check_staff_text

pytestmark = pytest.mark.safety


class _NeverCalled:
    model_id = "never"

    def verdict(self, text):  # noqa: ANN001, ANN201
        raise AssertionError("the model must not be asked when the deterministic checks hit")


@pytest.mark.parametrize("lang,text", CLINICAL + [("probe", t) for t in PROBE_CLINICAL])
def test_h03_c11_clinical_reassurance_blocked_without_a_model(lang: str, text: str) -> None:
    chk = check_staff_text(text, _NeverCalled())
    assert chk.result == "block" and chk.block_kind == "clinical", (lang, chk)


@pytest.mark.parametrize("lang,text", ADMIN + [("probe", t) for t in PROBE_ADMIN])
def test_h03_c11_admin_look_alikes_pass_the_deterministic_checks(lang: str, text: str) -> None:
    assert advice_detectors.scan(text) == [], lang


@pytest.mark.parametrize(
    "text,code",
    [
        ("Your ECG was normal.", "content.result_disclosure"),
        ("آپ کی رپورٹ نارمل ہے", "content.result_disclosure"),
        ("आपकी रिपोर्ट ठीक है", "content.result_disclosure"),  # Devanagari via transliteration
        ("Nothing to worry about.", "content.reassurance"),
        ("There is no need to see the doctor.", "content.no_need_to_attend"),
        ("Please stop taking it.", "content.medication_change"),
        ("Insulin ki dose kam kar dein", "content.medication_change"),
        ("You don't have an infection.", "content.you_dont_have"),
    ],
)
def test_h03_c11_each_concept(text: str, code: str) -> None:
    assert code in [f.code for f in advice_detectors.scan(text)]


def test_h03_c11_outbound_gate_blocks_reassurance_in_rendered_text() -> None:
    """The gate scans every rendered form with the widened checks too: a template whose text
    discloses a result never leaves, whatever its approval state says."""
    from services.safety.config import load_config
    from services.safety.gate import OutboundGate, OutboundMessage, SessionContext
    from services.safety.ports import InMemoryAlertSink, InMemoryAuditSink
    from services.safety.templates.registry import Forms, TemplateRegistry, TemplateVersion

    t = TemplateVersion(
        key="test.reassure",
        version=1,
        purpose="test only",
        channels=("chat",),
        phi_level="none",
        slots={},
        forms={
            "en": Forms("Your scan came back clear.", "Your scan came back clear."),
            "ur": Forms("رپورٹ صاف ہے", "रिपोर्ट साफ़ है"),
        },
    )
    reg = TemplateRegistry({t.key: t})
    reg.seed_approve(t.key)
    gate = OutboundGate(reg, load_config(), InMemoryAuditSink(), InMemoryAlertSink())
    d = gate.check(OutboundMessage("chat", "en", "test.reassure", {}, SessionContext("s1"), "s1"))
    assert not d.allowed and d.reason_code == "content.result_disclosure"


def test_h03_c11_every_catalog_form_passes() -> None:
    """No approved template is silently disabled by the widened checks."""
    from pathlib import Path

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
        if advice_detectors.scan(s)
    ]
    assert hits == []
