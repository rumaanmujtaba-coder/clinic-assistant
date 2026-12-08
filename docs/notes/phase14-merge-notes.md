# Phase 14 merge notes: drug-name correction (branch `phase14-drugnames`)

Standalone work: no migrations, no edits to the voice pipeline, chat engine or existing
services. The decision record is `docs/adr/draft-phase14-drugnames.md` (number it on merge).

## Integration points (one line each, not done on this branch)

1. **Voice (ASR final):** in the clinic-voice orchestrator, where a `final` transcript is
   handed to staff-facing views and the call record, add
   `dn = services.speech.drugnames.correct(final["text"])`, then store `dn.to_audit()` with
   the transcript's audit entry, next to the ASR model id / revision.
   - Red-flag rules and intent keep the **original** text.
   - Patient replies don't change: templates only.
2. **Staff/clinician transcript view:** show `original_text` beside `dn.marked_text`, and list
   `dn.flags` as "unrecognised / possible medicine: X?" items to confirm
   (urdu-script-convention §4.5, H08-C2).
3. **Consultation notes (Phase 9):** run `correct()` on each transcript segment before note
   drafting. Note statements naming a medicine link to the `DrugMention` span. Corrected names
   stay marked in the draft until the clinician approves (rule 3).
4. **Refill / pharmacy intents:** a medicine slot taken from speech is a staff-review item, never
   a confirmed slot. Flags and corrections both need staff confirmation before any action.
5. **Eval:** `eval/baselines/compare.py` (Phase 17) imports `correct` for the speech component.
   It reads the held-out recordings from `datasets/speech_recordings` (TEST, once).

## Routes to M-07 (> 90 %), to build at the merge (owner, 2026-12-08)

Text correction alone gives 2/7 on the spike clips. Three additions, each needing an ADR:

a. **Patient's own medication list first.** After identity verification, match against the
   patient's current medications (database), then the full formulary.
   - Build: `DrugNameCorrector(lexicon=patient_lexicon)` first, falling back to the full
     lexicon. This restricts the formulary rows; the rules don't change.
   - Gate: before verification, use the formulary only (no PHI-derived matching for unverified
     callers).
   - Mark the source on the mention ("patient list" / "formulary") for staff and audit.
   - Still a suggestion, still marked.
b. **Voice read-back.** Confirm a recognised drug name back to the caller ("Did you say
   Augmentin? 1 yes, 2 no") before acting on it.
   - Must be an **approved template** with a `drug_name` slot, and both template forms need
     approving: the display form and the Devanagari TTS form.
   - The slot value is the **formulary name**, type-validated against the formulary (system
     data), never the heard text. The output gate runs as for every message.
   - "No" or no answer → treat as unrecognised (staff review or callback); never retry with the
     next suggestion.
   - Rule 1 status: confirmed by the owner under the conditions below.
   - Never for dose or instruction content.
**Voice read-back: when the drug name counts as system data** (owner, 2026-12-08; rule 1).
All of these must hold. It is built at the merge on main, not on this branch.

1. **Typed slot.** The slot is a typed drug-name slot that can only be created by a formulary
   lookup and holds the canonical formulary name. It is never created from caller text.
2. **One template.** It is used only in ONE dedicated, approved read-back template ("Did you
   say X? 1 yes, 2 no"). The template is a question, never advice.
3. **Narrow gate exception.** The outbound gate's drug-name check gets an exception for exactly
   that template + slot type.
   - The dose, frequency and diagnosis checks still apply in full.
   - Every other template still blocks drug names.
4. **Safety tests:**
   - caller text can't reach the slot;
   - the exception doesn't apply to any other template;
   - a read-back with a dose or frequency is still blocked.

c. **ASR prompt biasing.** Whisper `prompt_ids` with formulary terms, combined with correction.
   - Option to measure; ideally the patient's list after verification, otherwise a fixed short
     list.
   - Spike: 0/7 → 3/7 (turbo + adapter), but that prompt contained the test drugs, and it
     pushed Urdu output into Latin.
   - Measure WER (M-05/M-06) and the script effect alongside. The held-out eval prompt must not
     contain the test drug list (M-07 rule).

If `correct()` raises (e.g. formulary missing), fall back to the uncorrected transcript plus a
"drug-name check unavailable" note for staff. Never block the call or the front desk on this
(rule 1, front desk never unreachable).

## Text for PROGRESS.md

> **Phase 14 (speech component): post-ASR drug-name correction** (branch `phase14-drugnames`,
> draft ADR). `services/speech/drugnames`: deterministic formulary matcher across Urdu script,
> Devanagari and Latin (phonetic skeletons + weighted edit distance + context cues), conservative:
> replace only above the thresholds, otherwise flag "possible drug name: X?", never a name
> outside the formulary; corrections always marked with the original. DEV (indicative):
> - **Spike clips, deployed ASR:** baseline 0/7 → **2/7**, 0 false corrections.
> - **Simulated ASR spellings on calls/consultations dev scripts:** 0/320 → 227/320, 0 false
>   corrections; 2.3 flags per 100 plain turns.
>
> Recording kit for held-out evidence in `datasets/speech_recordings` (60 utterances, TEST sheet
> frozen; not recorded yet). Safety tests in `tests/speech/test_drugnames_safety.py`. Routes to
> M-07 (patient medication list first, voice read-back, ASR prompt biasing) are to be built at
> the merge.

## Text for the hazard log (H08 row)

> **C5** Post-ASR drug-name correction (P14): formulary-only output, conservative thresholds
> (low confidence / ambiguous / short / ordinary-word matches are flagged, not replaced),
> corrections always marked with the heard original; audit payload per transcript. Safety tests
> `tests/speech/test_drugnames_safety.py`. DEV only: spike 0 false corrections on 7 mentions;
> simulated 0 false corrections on 320 variants and 597 plain turns.
>
> Status note: H08-C2 is implemented for speech (flags = "possible / unrecognised medicine").
>
> Residual risk: names misheard as ordinary words are missed. Real-audio accuracy is 2/7 on one
> speaker. M-07 remains open (Phase 17, held-out recordings).

Note: the brief called this hazard "H07". In the hazard log, drug-name errors are **H08**; H07
is hallucinated note content.

## Files

- `services/speech/drugnames/` (`corrector.py`, `phonetic.py`, `lexicon.py`, `vocab.py`,
  `common_words_train.txt`)
- `scripts/speech/build_drugname_vocab.py`
- `eval/speech/drugnames_dev.py`, `eval/speech/results/2026-12-08/drugnames_dev.{json,md}`
- `tests/speech/test_drugnames.py`, `tests/speech/test_drugnames_safety.py`
- `datasets/speech_recordings/` (script sheets, frozen TEST checksum, consent, README,
  manifest example, `build_manifest.py`)
