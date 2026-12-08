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
> frozen; not recorded yet). Safety tests in `tests/speech/test_drugnames_safety.py`. **Open:**
> one new safety test fails on a wrong test premise ("Cefixem"); reported to the owner, not
> edited (rule 7).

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
