"""Drug-name correction on a patient transcript line (voice ASR finals and typed chat; ADR 0029 §6).

STAFF-FACING ONLY (rule 1): the result is stored with the patient's line
(`chat_messages.drug_names`) and shown in the front-desk transcript; it never reaches a patient,
and the red-flag rules, classifier and intent keep reading the ORIGINAL text.

Patient medication list first (owner, 2026-12-08, route a): after identity verification the
line is matched against the verified patient's ACTIVE medications first, then the full
formulary. Before verification only the full formulary is used (no PHI-derived matching for an
unverified caller). Every mention carries its source (`patient_list` | `formulary`).
Merging rule per span: an EXACT full-formulary match always wins (a caller naming a medicine
that is not on their list is never "corrected" to one that is); otherwise a patient-list
match/correction wins; otherwise the full-formulary result stands.

`annotate()` never raises: if the corrector or the formulary fails, the line is stored
uncorrected with `{"unavailable": true}` ("drug-name check unavailable" for staff). The call and
the front desk are never blocked on this (rule 1, front desk never unreachable).
"""

from __future__ import annotations

import functools
import uuid

import psycopg

from services.speech.drugnames.corrector import (
    ALGORITHM_VERSION,
    CorrectionResult,
    DrugMention,
    DrugNameCorrector,
    mark,
)
from services.speech.drugnames.lexicon import Lexicon, load_lexicon

PATIENT_LIST = "patient_list"
FORMULARY = "formulary"
UNAVAILABLE = {"unavailable": True, "note": "drug-name check unavailable"}


@functools.cache
def _full() -> DrugNameCorrector:
    return DrugNameCorrector(load_lexicon())


def patient_formulary_ids(conn: psycopg.Connection, patient_id: uuid.UUID) -> frozenset[str]:
    """The verified patient's ACTIVE medications (system data)."""
    rows = conn.execute(
        "SELECT DISTINCT formulary_id FROM clinic.medications "
        "WHERE patient_id = %s AND status = 'active'",
        (patient_id,),
    ).fetchall()
    return frozenset(r[0] for r in rows)


def patient_corrector(ids: frozenset[str]) -> DrugNameCorrector | None:
    full = _full().lex
    surfaces = tuple(s for s in full.surfaces if s.formulary_id in ids)
    if not surfaces:
        return None
    return DrugNameCorrector(Lexicon(surfaces, full.sha256))


def _overlaps(a: DrugMention, b: DrugMention) -> bool:
    return a.start < b.end and b.start < a.end


def merge(
    text: str, patient: CorrectionResult | None, full: CorrectionResult
) -> tuple[tuple[DrugMention, str], ...]:
    """(mention, source) per span, by the module's merging rule."""
    chosen: list[tuple[DrugMention, str]] = []
    recognised = ("matched", "corrected")
    plist = [m for m in (patient.mentions if patient else ()) if m.action in recognised]
    for m in plist:
        exact_full = [f for f in full.mentions if _overlaps(f, m) and f.method.startswith("exact")]
        if exact_full:
            continue  # an exact formulary name wins
        chosen.append((m, PATIENT_LIST))
    for f in full.mentions:
        if not any(_overlaps(f, m) for m, _ in chosen):
            chosen.append((f, FORMULARY))
    chosen.sort(key=lambda x: x[0].start)
    return tuple(chosen)


def annotate(
    text: str,
    *,
    conn: psycopg.Connection | None = None,
    verified_patient_id: uuid.UUID | None = None,
) -> dict:
    """The `chat_messages.drug_names` payload for one patient line. Never raises."""
    try:
        full = _full().correct(text)
        patient = None
        if verified_patient_id is not None and conn is not None:
            pc = patient_corrector(patient_formulary_ids(conn, verified_patient_id))
            patient = pc.correct(text) if pc is not None else None
        merged = merge(text, patient, full)
        mentions = [m for m, _ in merged]
        return {
            "algorithm_version": ALGORITHM_VERSION,
            "lexicon_sha256": full.lexicon_sha256,
            "patient_list_used": patient is not None,
            "marked_text": mark(text, mentions),
            "mentions": [{**m.to_dict(), "source": src} for m, src in merged],
        }
    except Exception:  # noqa: BLE001 - never block the call or the chat on this
        return dict(UNAVAILABLE)


def readback_candidate(payload: dict | None) -> tuple[str, str] | None:
    """(formulary_id, canonical name) of the ONE recognised (matched / corrected) mention in a
    stored payload, or None (none, several, or only flagged: staff review, no read-back)."""
    if not payload or payload.get("unavailable"):
        return None
    ms = payload.get("mentions", [])
    recognised = [m for m in ms if m.get("action") in ("matched", "corrected")]
    names = {(m["name"], tuple(m["formulary_ids"])) for m in recognised}
    if len(names) != 1:
        return None
    name, ids = next(iter(names))
    return (ids[0], name) if len(ids) == 1 else None


__all__ = [
    "FORMULARY",
    "PATIENT_LIST",
    "UNAVAILABLE",
    "annotate",
    "merge",
    "patient_corrector",
    "patient_formulary_ids",
    "readback_candidate",
]
