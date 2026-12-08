"""Post-ASR drug-name correction against the formulary (Phase 14; draft ADR; hazard H08).

Interface (standalone; integration points in docs/notes/phase14-merge-notes.md):

    from services.speech.drugnames import correct
    result = correct(asr_text)        # CorrectionResult
    result.marked_text                # staff/clinician text: corrections marked, originals shown
    result.mentions                   # DrugMention: span, original, action, name, confidence ...
    result.to_audit()                 # audit payload (caller adds ASR model id, transcript id)

Staff-facing only: never a source of patient-bound text (CLAUDE.md rule 1).
"""

from services.speech.drugnames.corrector import (
    ALGORITHM_VERSION,
    CorrectionResult,
    DrugMention,
    DrugNameCorrector,
    NotInFormulary,
    correct,
)

__all__ = [
    "ALGORITHM_VERSION",
    "CorrectionResult",
    "DrugMention",
    "DrugNameCorrector",
    "NotInFormulary",
    "correct",
]
