# OmniVoice discovery (read-only), 2026-12-22

Scope: read-only discovery before integrating k2-fsa/OmniVoice as the Urdu call voice. Nothing in
code, config, tests, containers or the database was changed. No audio was saved in the repo.
Test text was synthetic (one appointment sentence, no patient data).

## 1. Licence: BLOCKER

| Item | Licence | Source |
|---|---|---|
| Code (github.com/k2-fsa/OmniVoice) | Apache-2.0 | GitHub repo licence + LICENSE file |
| **Pre-trained model weights** (huggingface.co/k2-fsa/OmniVoice) | **CC-BY-NC** (non-commercial) | Model card "License" section: "The pre-trained model is licensed under the CC-BY-NC due to constraints from its training data (e.g., Emilia)." No `license:` field in the card metadata. |

Rule 5 allows only open-weight models **with commercial licences** listed in `docs/licences.md`.
CC-BY-NC weights do not meet that, so OmniVoice can't be used for clinic calls unless the project
owner records a deliberate deviation (rule 13) or a commercially licensed checkpoint is found.
Base model per the card: Qwen/Qwen3-0.6B. Hub revision seen: `3fc979d1cd72492cd679c5ac2611e0d7ac047ba1`.

## 2. Service at http://10.170.1.143:8090

- **Server**: vLLM-Omni (OpenAI-compatible). `GET /version` → `0.23.1rc1.dev1406+g239fc7355`.
- **Model id** (`GET /v1/models`): `k2-fsa/OmniVoice`, owned by `vllm`. No model version or revision
  is reported.
- **Endpoints**: `POST /v1/audio/speech`, `POST /v1/audio/speech/batch`, `POST /v1/audio/generate`,
  `GET|POST /v1/audio/voices`, `DELETE /v1/audio/voices/{name}`, `GET /health`.
  Note: anyone on the network can upload or delete voices. There is no auth.
- **Request format** (`POST /v1/audio/speech`, JSON):
  `{"model": "k2-fsa/OmniVoice", "input": "<text>", "voice": "<name>", "response_format": "wav"}`.
  Other fields: `speed` (0.25–4.0), `language`, `instructions`, `task_type`
  (CustomVoice/VoiceDesign/Base), `ref_audio`/`ref_text` (cloning per request), `seed`
  (deterministic output), `stream` + `stream_format` (`audio` or `sse`), `word_timestamps`.
- **Output**: `wav` → RIFF PCM 16-bit **mono 24 000 Hz**; `mp3` → 64 kbps, 24 kHz mono. Other
  OpenAI formats were not tried.
- **Urdu script**: accepted directly (Nastaliq/Arabic-script input, no transliteration).
- **Latency**: one short sentence ("آپ کی ملاقات کل صبح دس بجے ہے۔", 2.44 s of audio) took
  **~2.27 s** end to end (2 successful samples). That is about real time for the whole file, so
  calls should use pre-rendered template audio, not synthesis on the fly.
- **Reliability: inconsistent voice registry.** 3 of 5 identical requests with `voice=assistant-ur`
  returned HTTP 400 `Invalid voice 'assistant-ur'. Supported: none`, and one `GET /v1/audio/voices`
  returned an empty list. This looks like several backends behind one address, not all with the
  uploaded voices. A render job must retry on that error and check the output is audio.

### Voices (17, all uploaded reference clips; no built-in voices)

Gender as stated in each voice's `speaker_description`. "?" = not stated.

| Voice | Language | Gender | Reference source (from `consent`) |
|---|---|---|---|
| assistant-ur | Urdu | Female | Synthetic voice, no real person |
| assistant-en | English (British RP) | Female | Synthetic voice, no real person |
| english-assistant-v1 | English (British RP) | Female | Synthetic voice, no real person |
| assistant-pk | Urdu (+ English) | Female | FLEURS ur_pk, real speaker, CC-BY-4.0 |
| assistant-ur-candidate | Urdu | ? | Recorded in browser by the other deployment's operator (real person) |
| cga-custom | Urdu | ? | ElevenLabs TTS output supplied by another deployment owner |
| urdu_clean | Urdu | ? | Synthetic voice |
| urdu_male5 | Urdu | Male (by name only) | Synthetic voice |
| clean-pk_1537_ref, clean-pk_1539_ref, clean-pk_1643_ref | Urdu | ? | FLEURS ur_pk, real speakers, CC-BY-4.0 |
| pk-cand-1537, -1538, -1539, -1585, -1643, -1654 | Urdu | ? | FLEURS ur_pk, real speakers, CC-BY-4.0 |

All voices belong to other teams' deployments (banking/"CGA" assistants). None is ours.

## 3. Plan for the integration session

0. **Licence decision first.** Without the owner's recorded deviation for the CC-BY-NC weights (or a
   commercial checkpoint), stop: no integration work.
1. **Licence deviation record**: an ADR for the deviation and the model choice, plus an entry in
   `docs/licences.md` (via `scripts.models.licence_report`) that names the CC-BY-NC weights, the Apache-2.0
   code and the voice reference licence (e.g. FLEURS CC-BY-4.0 attribution).
2. **Egress allow-list**: add `10.170.1.143:8090` to the allow-list for the render job only, the
   way the other shared services are listed. No calls to the Hub at runtime.
3. **Voice choice**: upload **our own** voice under a clinic-specific name and don't depend on
   other teams' voices, which can be deleted without notice. Candidate: a synthetic female
   reference, or `assistant-ur` if the owner accepts it. Pin `seed` for repeatable renders.
4. **Re-render the Urdu template audio**: batch-render every approved Urdu template/FAQ audio offline
   from approved text only (rule 1), with retry on the "Supported: none" 400, a WAV/duration check,
   resampling to the telephony rate, and owner listening review before switching over.
5. **Kokoro fallback**: keep the Kokoro Urdu audio. If OmniVoice audio is missing or fails, or the
   service is down, use Kokoro. The front-desk paths stay non-AI (rule 1).
6. **Audit fields**: for each rendered clip store TTS engine (`omnivoice`/`kokoro`), model id,
   server version, voice name, seed, template id + version, audio hash, and whether the fallback was used (rule 4).
7. **GPU budget**: confirm in ADR 0002 whose budget this shared service counts against.
