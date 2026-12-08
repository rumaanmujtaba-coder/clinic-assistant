# Speech recordings kit (held-out evidence for drug-name correction)

**Status:** kit prepared (Phase 14, 2026-12-08). **Nothing recorded yet.** Recording is a
project-owner task. The TEST list is used **once**, in Phase 17 (M-07, M-23 speech component).

## Why

The only real audio so far is the 12 spike clips: one speaker, one device, dev-only. The drug-name
correction (`services/speech/drugnames`) needs held-out audio from **several speakers** to show it
beats the off-the-shelf ASR (whisper-large-v3-turbo + Urdu LoRA, no correction).

## Contents

| File | What |
|---|---|
| `script_dev.csv` | 30 utterances for development (tuning allowed) |
| `script_test.csv` | 30 utterances, **held-out TEST**: never used for tuning, prompts or iteration (rule 8); run once in Phase 17 |
| `frozen/script_test.sha256` | checksum of the TEST sheet; never edit the sheet (rule 7) |
| `consent.md` | consent statement for colleague readers |
| `manifest.example.json` | manifest format (sha256, speaker ids, split, reference) |
| `build_manifest.py` | builds `manifest.json` from the recorded files (offline) |

Sheet columns: `utt_id, split, family, language (en/ur/mixed), intent (booking/refill/question),
text, drug_names, formulary_ids`. Text follows the Urdu convention: Urdu words in Urdu script,
English words (including drug names) in Latin. Mixed utterances are written in Roman Urdu.
Every drug name is a formulary name (checked when the sheets were written). Each utterance is its
own `family`; dev and test share no sentences. The test sheet has 34 drug mentions (32 distinct
names): 25 names do not appear in dev at all (generalisation); 7 (Augmentin, Brufen, Ciproxin,
Glucophage, Panadol, Ponstan, Risek: the spike's hard cases) recur in new sentences.

**Provenance:** synthetic sentences written by Claude Code (Phase 14). The TEST sheet was
written **after** the corrector's thresholds were set on dev, and the corrector has never been run
on it. Not reviewed (ADR 0005: no clinician; review fields stay empty).

## Recording instructions (for the project owner)

1. **Readers:** 2–4 colleagues, ideally mixed gender and age, at least two comfortable reading
   Urdu script. Each reads **both sheets** (dev and test), one take per line (re-take if they
   stumble: keep the best, or record `t2`). Each reader signs `consent.md` first; assign speaker
   ids `S01`… in order. Names stay on the paper form, never in files.
2. **Device:** their own phone's built-in voice recorder (that is the realistic channel). Note
   the phone model in `speakers.json`. No headset needed.
3. **Room:** quiet room, door closed, fans/AC off if possible, phone 20–30 cm from the mouth,
   on a table (not handheld). Normal speaking pace, as if calling the clinic. Don't spell or
   over-pronounce drug names; say them the way a patient would.
4. **One file per utterance**, 1 s of silence before and after speaking. If the recorder makes
   one long file, the owner splits it later; keep the original too.
5. **File names:** `<speaker_id>_<utt_id>_t<take>.m4a`, e.g. `S02_rt14_t1.m4a`. Put them in
   `datasets/speech_recordings/audio/<speaker_id>/` on the Spark. **Never commit audio**
   (gitignored), never upload it anywhere (rule 5).
6. **Content check:** readers read only the sheet. If anyone adds a real name or personal detail,
   delete that take (rule 6).
7. **Manifest:** write `speakers.json` (list of `{speaker_id, consent_ref, l1, device}`), then
   `uv run python -m datasets.speech_recordings.build_manifest --speakers speakers.json`. It
   refuses unknown file names, unknown utterances, speakers without consent, and a changed TEST
   sheet. Commit `manifest.json` (hashes + speaker ids only).
8. **Conversion for ASR:** 16 kHz mono PCM16 WAV derived copies (as `datasets/spike_audio/wav`)
   are generated at evaluation time, never committed.

## Use

- DEV recordings: may be used to tune `services/speech/drugnames` (thresholds, vocab).
- TEST recordings: Phase 17 only, once, through `eval/baselines/compare.py` (paired bootstrap of
  baseline vs corrected). Before that, register the set (card, frozen checksum of the manifest
  test items) with `datasets.tools` so the leakage check covers it.
