# eval/speech: Phase 7 part 1 speech measurements (ADR 0025). DEV ONLY

Inputs: `datasets/spike_audio/wav` (12 clips, one speaker, DEV-only; ADR 0005). The calls and
consultation DEV sets are text scripts only (no audio yet). Numbers are indicative.

clinic-asr / clinic-tts publish no port, so the client runs in a throwaway container on
clinic-internal (no internet route):

```bash
docker compose -f deploy/compose.yaml --profile app up -d --no-deps asr tts
uv run python -m scripts.speech.prerender_templates          # approved templates -> audio cache
docker run --rm --network clinic-internal --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$PWD/eval/speech:/e" -v "$PWD/datasets/spike_audio/wav:/wav:ro" \
  --entrypoint python3 clinic-asr:0.1 /e/client.py /wav /e/results/<date>/raw.json \
  /e/results/<date>/template_request.json
uv run python -m eval.speech.score eval/speech/results/<date>
uv run python -m scripts.serving.measure --label <label>     # memory footprint per service
```

`template_request.json` names one approved template (key, version, content hash from the cache
index) and synthetic slot values in each language's TTS form. WER uses the Urdu convention
(`eval/spikes/score_asr.py`: strict and script-insensitive). Groups: en = clips 01–03, ur = 04–07,
code_switched = 08–12.

## Phase 14: drug-name correction (DEV only)

```bash
uv run python -m eval.speech.drugnames_dev        # -> results/<date>/drugnames_dev.{json,md}
```

Spike clips: transcripts of the deployed clinic-asr from `results/2026-12-07/raw.json`
(re-run 2026-12-08: identical). Text part: **simulated** ASR spellings of drug mentions in the
calls and consultations **dev** scripts (rule-generated, not ASR output). ADR 0029:
`docs/adr/0029-drug-name-correction.md`.
