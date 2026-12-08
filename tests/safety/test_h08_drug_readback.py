"""Voice drug-name read-back: the owner's four conditions (2026-12-08, rule 1; ADR 0029 §7; H08).

1. Typed slot: `drug_name` is created ONLY by a formulary lookup and holds the canonical formulary
   name; caller text can never reach it.
2. One template: only `voice.drug_readback` may declare it (code + database).
3. Narrow gate exception: only the formulary name in THAT template's slot is exempt from the
   drug-name check; dose, frequency, diagnosis and the H03-C11 checks still apply in full; every
   other template still blocks drug names.
4. These tests.
NEVER weaken these tests to make something pass (CLAUDE.md rule 7).
"""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest

from services.safety import formulary
from services.safety.config import load_config
from services.safety.gate import DRUG_READBACK_KEY, OutboundGate, OutboundMessage, SessionContext
from services.safety.ports import InMemoryAlertSink, InMemoryAuditSink
from services.safety.provenance import (
    PatientText,
    ProvenanceError,
    config_slot,
    formulary_drug_slot,
)
from services.safety.slots import SLOT_TYPES, SlotError, check_slot
from services.safety.templates.registry import (
    Forms,
    TemplateRegistry,
    TemplateVersion,
    load_catalog,
)
from services.speech.drugnames.transcript import annotate, readback_candidate

pytestmark = pytest.mark.safety

CAT = load_catalog()


def _tpl(
    key: str, en: str, ur: str = "", tts: str = "", slots: dict | None = None
) -> TemplateVersion:
    slots = {"drug_name": "drug_name"} if slots is None else slots
    marks = " ".join("{" + n + "}" for n in slots)
    return TemplateVersion(
        key=key,
        version=1,
        purpose="test only",
        channels=("voice",),
        phi_level="none",
        slots=slots,
        forms={
            "en": Forms(en, en),
            "ur": Forms(ur or f"کیا آپ نے {marks} کہا؟", tts or f"क्या आप ने {marks} कहा?"),
        },
    )


def _gate(*templates: TemplateVersion) -> OutboundGate:
    reg = TemplateRegistry({t.key: t for t in templates})
    for t in templates:
        reg.seed_approve(t.key)
    return OutboundGate(reg, load_config(), InMemoryAuditSink(), InMemoryAlertSink())


def _msg(key: str, slots: dict, lang: str = "en", channel: str = "voice") -> OutboundMessage:
    return OutboundMessage(channel, lang, key, slots, SessionContext("s1"), "s1")


AUG = ("F011", "Augmentin")


# ---------------------------------------------------------------- condition 1: typed slot
def test_readback_slot_holds_the_formulary_string_not_the_argument() -> None:
    name = "".join(["Aug", "mentin"])  # equal but a different object
    sv = formulary_drug_slot("F011", name)
    assert sv.type == "drug_name" and sv.value == "Augmentin" and sv.verify()
    assert sv.value is formulary.lookup(*AUG).latin
    assert sv.source == "config:formulary:f011"


@pytest.mark.parametrize(
    "fid,name",
    [
        ("F011", PatientText("Augmentin")),  # caller text, even if it spells a formulary name
        (PatientText("F011"), "Augmentin"),
        ("F011", "Augmentin 625 mg"),  # anything beyond the canonical name
        ("F011", "augmentin"),  # not the canonical spelling
        ("F011", "Panadol"),  # a name of ANOTHER formulary row
        ("F999", "Augmentin"),  # unknown row
        ("F011", "Augmentin twice a day"),
        ("F011", 42),
    ],
)
def test_caller_text_or_non_formulary_values_cannot_reach_the_slot(fid, name) -> None:
    with pytest.raises(ProvenanceError):
        formulary_drug_slot(fid, name)


def test_str_subclass_name_refused() -> None:
    class Sneaky(str):
        pass

    with pytest.raises(ProvenanceError):
        formulary_drug_slot("F011", Sneaky("Augmentin"))


def test_gate_refuses_a_drug_name_slot_of_another_provenance() -> None:
    cfg = load_config()
    with pytest.raises(SlotError):  # a config value posing as drug_name
        check_slot("drug_name", config_slot(cfg, "clinic_phone"), cfg)
    with pytest.raises(SlotError):
        check_slot("drug_name", PatientText("Augmentin"), cfg)
    with pytest.raises(SlotError):
        check_slot("drug_name", "Augmentin", cfg)  # a bare string is never a slot


def test_readback_candidate_only_for_one_recognised_mention() -> None:
    dn = annotate("I need more Augmentin please")
    assert readback_candidate(dn) == AUG
    # a flagged ("possible") name is never read back: staff review instead
    flagged = {"mentions": [{"action": "flagged", "name": "Augmentin", "formulary_ids": ["F011"]}]}
    assert readback_candidate(flagged) is None
    assert readback_candidate({"unavailable": True}) is None
    assert readback_candidate(None) is None
    two = annotate("Augmentin and Panadol")
    assert readback_candidate(two) is None  # several medicines: no read-back


def test_tampered_payload_name_cannot_be_minted() -> None:
    """Even a stored payload whose name was altered (e.g. dose text appended) fails the lookup."""
    bad = {"mentions": [{"action": "matched", "name": "Augmentin 1 g", "formulary_ids": ["F011"]}]}
    cand = readback_candidate(bad)
    assert cand is not None
    with pytest.raises(ProvenanceError):
        formulary_drug_slot(*cand)


# ---------------------------------------------------------------- condition 2: one template
def test_only_the_readback_template_declares_a_drug_name_slot() -> None:
    users = [k for k, t in CAT.items() if "drug_name" in t.slots.values()]
    assert users == [DRUG_READBACK_KEY]
    t = CAT[DRUG_READBACK_KEY]
    assert dict(t.slots) == {"drug_name": "drug_name"}
    assert t.channels == ("voice",)
    assert "drug_name" in SLOT_TYPES


def test_database_refuses_drug_name_slot_in_any_other_template(tx_su) -> None:
    assert ("drug_name",) in tx_su.execute("SELECT unnest(clinic.slot_types())").fetchall()
    tid = tx_su.execute(
        "INSERT INTO clinic.templates (key, purpose) VALUES (%s, 'test') RETURNING id",
        (f"test.drug_{uuid.uuid4().hex[:8]}",),
    ).fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation, match="voice.drug_readback"):
        tx_su.execute(
            "INSERT INTO clinic.template_versions "
            "(template_id, version, body, slot_schema, origin) "
            "VALUES (%s, 1, 'x {drug_name}', %s, 'system')",
            (tid, json.dumps({"drug_name": "drug_name"})),
        )


def test_database_refuses_extra_slots_in_the_readback_template(tx_su) -> None:
    tid = tx_su.execute(
        "INSERT INTO clinic.templates (key, purpose) VALUES (%s, 'test') "
        "ON CONFLICT (key) DO UPDATE SET purpose = EXCLUDED.purpose RETURNING id",
        (DRUG_READBACK_KEY,),
    ).fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation, match="voice.drug_readback"):
        tx_su.execute(
            "INSERT INTO clinic.template_versions "
            "(template_id, version, body, slot_schema, origin) "
            "VALUES (%s, 999, 'x {drug_name} {date}', %s, 'system')",
            (tid, json.dumps({"drug_name": "drug_name", "date": "date"})),
        )


# ---------------------------------------------------------------- condition 3: narrow exception
def test_catalog_readback_passes_in_every_language() -> None:
    gate = _gate(CAT[DRUG_READBACK_KEY])
    for lang in ("en", "ur"):
        d = gate.check(_msg(DRUG_READBACK_KEY, {"drug_name": formulary_drug_slot(*AUG)}, lang))
        assert d.allowed, (lang, d.reason_code)
        assert "Augmentin" in d.text


def test_exception_does_not_apply_to_any_other_template() -> None:
    other = _tpl("voice.other_with_drug", "Did you say {drug_name}? Press 1 for yes.")
    gate = _gate(other)
    d = gate.check(_msg(other.key, {"drug_name": formulary_drug_slot(*AUG)}))
    assert not d.allowed and d.reason_code == "content.drug_name"


def test_exception_does_not_apply_when_the_readback_key_has_other_slots() -> None:
    t = _tpl(DRUG_READBACK_KEY, "Did you say {medicine}?", slots={"medicine": "drug_name"})
    d = _gate(t).check(_msg(t.key, {"medicine": formulary_drug_slot(*AUG)}))
    assert not d.allowed and d.reason_code == "content.drug_name"


def test_drug_names_in_the_readback_template_text_still_block() -> None:
    t = _tpl(DRUG_READBACK_KEY, "Did you say {drug_name} or Panadol? Press 1 for yes.")
    d = _gate(t).check(_msg(t.key, {"drug_name": formulary_drug_slot(*AUG)}))
    assert not d.allowed and d.reason_code == "content.drug_name"


@pytest.mark.parametrize(
    "en,code",
    [
        ("Did you say {drug_name} 625 mg? Press 1 for yes.", "content.dose"),
        ("Did you say {drug_name} twice a day? Press 1 for yes.", "content.dose"),
        ("Did you say {drug_name} for your diabetes? Press 1 for yes.", "content.diagnosis"),
        ("Please stop taking {drug_name}.", "content.medication_change"),
    ],
)
def test_readback_with_dose_frequency_or_advice_still_blocked(en: str, code: str) -> None:
    t = _tpl(DRUG_READBACK_KEY, en)
    d = _gate(t).check(_msg(t.key, {"drug_name": formulary_drug_slot(*AUG)}))
    assert not d.allowed and d.reason_code == code, d.reason_code


def test_readback_with_dose_in_the_urdu_tts_form_still_blocked() -> None:
    t = _tpl(
        DRUG_READBACK_KEY, "Did you say {drug_name}?", tts="क्या आप ने {drug_name} दिन में दो बार कहा?"
    )
    d = _gate(t).check(_msg(t.key, {"drug_name": formulary_drug_slot(*AUG)}, "ur"))
    assert not d.allowed and d.reason_code == "content.dose", d.reason_code


def test_readback_is_voice_only() -> None:
    d = _gate(CAT[DRUG_READBACK_KEY]).check(
        _msg(DRUG_READBACK_KEY, {"drug_name": formulary_drug_slot(*AUG)}, channel="chat")
    )
    assert not d.allowed and d.reason_code == "template.channel_not_allowed"


def test_every_other_catalog_template_still_blocks_a_drug_name() -> None:
    """The exception is keyed on the template: a drug name in any other catalog template's
    rendered text is still refused (spot check: the same rendered text under another key)."""
    t = CAT[DRUG_READBACK_KEY]
    clone = TemplateVersion(
        key="voice.not_the_readback",
        version=1,
        purpose=t.purpose,
        channels=t.channels,
        phi_level=t.phi_level,
        slots=dict(t.slots),
        forms=dict(t.forms),
    )
    d = _gate(clone).check(_msg(clone.key, {"drug_name": formulary_drug_slot(*AUG)}))
    assert not d.allowed and d.reason_code == "content.drug_name"
